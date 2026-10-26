"""The spending cap for live runs, and the only code that reads the API key.

Every request first reserves its worst possible cost in a ledger on disk; the reservation is replaced by
the measured cost when the response arrives. If the process dies in between, the reservation stays
charged. The sum over the ledger can therefore never exceed ``CAP_USD``, across processes and restarts.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from pathlib import Path

from .cases import ROOT

CAP_USD = 4.00  # for all live calls of this benchmark together
LEDGER = ROOT / "live" / "ledger.json"
# USD per million tokens, claude-haiku-5-5: prompts up to 100,000 tokens, and longer ones
PRICES = {"claude-haiku-5-5": ({"input": 0.10, "write": 0.125, "read": 0.01, "output": 0.50},
                               {"input": 0.50, "write": 0.625, "read": 0.05, "output": 2.50})}
LONG_PROMPT = 100_000


class BudgetExceeded(RuntimeError):
    pass


def load_key() -> str:
    """From ANTHROPIC_API_KEY, else from the file named by HELIX_KEY_FILE. Never log the result."""
    if key := os.environ.get("ANTHROPIC_API_KEY"):
        return key
    path = os.environ.get("HELIX_KEY_FILE")
    if not path:
        raise RuntimeError("live mode needs ANTHROPIC_API_KEY, or HELIX_KEY_FILE naming an env file")
    for line in Path(path).read_text().splitlines():
        name, _, value = line.strip().removeprefix("export ").partition("=")
        if name.strip() == "ANTHROPIC_API_KEY" and value.strip():
            return value.strip().strip("'\"")
    raise RuntimeError("the key file has no ANTHROPIC_API_KEY")


def worst_case(model: str, prompt_bytes: int, max_tokens: int) -> float:
    """A token is at least one byte of the request; 2,000 more cover the text the API adds for tools."""
    tokens = prompt_bytes + 2000
    p = PRICES[model][tokens > LONG_PROMPT]
    return (tokens * p["write"] + max_tokens * p["output"]) / 1e6


def actual(model: str, usage: dict[str, int]) -> float:
    prompt = usage["input"] + usage["write"] + usage["read"]
    p = PRICES[model][prompt > LONG_PROMPT]
    return sum(usage[k] * p[k] for k in p) / 1e6


class Ledger:
    def __init__(self, path: Path = LEDGER, cap: float = CAP_USD):
        self.path, self.cap = path, min(cap, CAP_USD)

    def _change(self, fn):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".json.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = json.loads(self.path.read_text()) if self.path.exists() else {"settled": 0.0, "requests": 0, "open": {}}
            out = fn(data)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1) + "\n")
            tmp.replace(self.path)
            return out

    def spent(self) -> float:
        return self._change(lambda d: d["settled"] + sum(r["usd"] for r in d["open"].values()))

    def left(self) -> float:
        return self.cap - self.spent()

    def reserve(self, usd: float, what: str = "") -> str:
        def fn(d):
            total = d["settled"] + sum(r["usd"] for r in d["open"].values())
            if total + usd > self.cap:
                raise BudgetExceeded(f"{total:.4f} USD spent or reserved, {usd:.4f} more would pass the cap of {self.cap:.2f}")
            rid = uuid.uuid4().hex[:12]
            d["open"][rid] = {"usd": usd, "what": what, "time": time.time()}
            d["requests"] += 1
            return rid

        return self._change(fn)

    def settle(self, rid: str, usd: float) -> None:
        def fn(d):
            d["open"].pop(rid)
            d["settled"] += usd

        self._change(fn)


SHARES = {"lean": 0.55}  # USD that one comparison may take out of the total, see benchmark/README.md


class Share(Ledger):
    """A part of the total set aside for one comparison. Every request has to fit into both."""

    def __init__(self, name: str, whole: Ledger | None = None):
        self.whole = whole or Ledger()
        super().__init__(self.whole.path.with_name(f"ledger-{name}.json"), SHARES[name])
        self.pairs: dict[str, str] = {}

    def reserve(self, usd: float, what: str = "") -> str:
        rid = super().reserve(usd, what)
        try:
            self.pairs[rid] = self.whole.reserve(usd, what)
        except BudgetExceeded:
            super().settle(rid, 0.0)  # nothing was sent
            raise
        return rid

    def settle(self, rid: str, usd: float) -> None:
        self.whole.settle(self.pairs.pop(rid), usd)
        super().settle(rid, usd)

    def left(self) -> float:
        return min(super().left(), self.whole.left())
