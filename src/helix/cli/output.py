"""Terminal output. Repository text is untrusted, so control characters never reach the terminal."""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Iterable

from pydantic import BaseModel
from rich.console import Console
from rich.table import Table
from rich.text import Text

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
out = Console(highlight=False, soft_wrap=True)
err = Console(stderr=True, highlight=False, soft_wrap=True)

STYLES = {
    "verified_regression": "bold red", "detected": "red", "suspected": "yellow", "critical": "bold red",
    "warning": "yellow", "verified_compatible": "green", "approved": "green", "committed": "green",
    "approved, selected checks passed": "green", "committed, selected checks passed": "green",
    "approved, not tested": "yellow", "committed, not tested": "yellow",
    "approved, not known to be tested": "yellow", "committed, not known to be tested": "yellow",
    "needs_revision": "red", "escalated": "bold red", "stale": "red", "suspect": "yellow",
}


def clean(v: Any) -> str:
    if isinstance(v, float):
        v = f"{v:.2f}"
    return _CONTROL.sub("\N{REPLACEMENT CHARACTER}", "" if v is None else str(getattr(v, "value", v)))


def say(text: Any = "", style: str | None = None, to: Console | None = None) -> None:
    (to or out).print(Text(clean(text), style=style or ""))


def plain(v: Any) -> Any:
    if isinstance(v, BaseModel):
        return v.model_dump(mode="json")
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    return v


def dump(v: Any) -> None:
    sys.stdout.write(json.dumps(plain(v), indent=2, default=str) + "\n")


def table(rows: Iterable[Iterable[Any]], *cols: str, empty: str = "none") -> None:
    rows = list(rows)
    if not rows:
        return say(empty, "dim")
    t = Table(box=None, pad_edge=False, header_style="dim")
    for c in cols:
        t.add_column(c, overflow="fold")
    for r in rows:
        cells = [clean(x) for x in r]
        t.add_row(*(Text(c, style=STYLES.get(c, "")) for c in cells))
    out.print(t)
