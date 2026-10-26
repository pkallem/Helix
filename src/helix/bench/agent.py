"""A small coding agent: a loop around the Messages API with file tools confined to one directory.

The model never gets a shell. Tests run in the project's sandbox, on a copy of the working tree.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..sdk.testoutput import brief
from .budget import Ledger, actual, load_key, worst_case
from .runner import directory_box, pytest_in

MODEL = os.environ.get("HELIX_BENCH_MODEL", "claude-haiku-5-5")
EFFORT = "low"
MAX_TOKENS = 6000
MAX_TURNS = 40  # requests per agent and run, rework included
MAX_COST = 0.05  # USD per agent and run
OUTPUT_LIMIT = 6000  # characters of one tool result
TEST_LIMIT = 2500  # characters of test output, after decoration and repeated errors are left out

SYSTEM = """You are a software developer working on a small Python repository. Do the task you are given, \
completely and with as few changes as it needs. Follow the names and signatures in the task exactly. \
Add tests for your change in a new test file with a name specific to the task, next to the existing tests, and update \
existing tests that your change makes wrong. Run the tests before you finish. When everything is done, reply with \
one short sentence and no tool call. All paths are relative to the repository root."""


def _tool(name: str, description: str, required: dict[str, str], optional: dict[str, str] | None = None) -> dict:
    kinds = {"str": {"type": "string"}, "int": {"type": "integer"}, "list": {"type": "array", "items": {"type": "string"}}}
    props = {}
    for k, v in {**required, **(optional or {})}.items():
        kind, _, text = v.partition(":")
        props[k] = {**kinds[kind], "description": text}
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}}


TOOLS = [
    _tool("list_files", "List all files of the repository.", {}),
    _tool("read_file", "Read a file.", {"path": "str:File path"},
          {"start": "int:First line, from 1", "end": "int:Last line"}),
    _tool("search", "Find lines that contain a text (no regular expressions) in all files.", {"text": "str:Text to find"}),
    _tool("edit_file", "Replace one occurrence of a text in a file. The old text must occur exactly once.",
          {"path": "str:File path", "old": "str:Exact text to replace", "new": "str:Replacement"}),
    _tool("write_file", "Create a file, or replace a whole file.", {"path": "str:File path", "content": "str:Content"}),
    _tool("delete_file", "Delete a file.", {"path": "str:File path"}),
    _tool("run_tests", "Run pytest in a sandbox and return its result and failures.", {},
          {"paths": "list:Test files; everything if left out"}),
]


class ProviderError(RuntimeError):
    """The API failed for reasons that have nothing to do with the agent."""


class LimitReached(RuntimeError):
    pass


@dataclass
class Usage:
    requests: int = 0
    input: int = 0
    write: int = 0
    read: int = 0
    output: int = 0
    usd: float = 0.0

    def add(self, u: dict[str, int], usd: float) -> None:
        self.requests += 1
        self.usd += usd
        for k, v in u.items():
            setattr(self, k, getattr(self, k) + v)

    @property
    def tokens(self) -> int:
        return self.input + self.write + self.read + self.output


_client = None
_client_lock = threading.Lock()


def client():
    global _client
    with _client_lock:
        if _client is None:
            import anthropic

            # Retries are made here, each with its own reservation, and not inside the SDK.
            _client = anthropic.Anthropic(api_key=load_key(), max_retries=0, timeout=180)
        return _client


def request(ledger: Ledger, usage: Usage, what: str, **params):
    """One Messages call under the cap. Raises BudgetExceeded before anything is sent that could pass it."""
    import anthropic

    def plain(o):
        return o.model_dump() if hasattr(o, "model_dump") else str(o)

    size = len(json.dumps(params, default=plain).encode())
    failures = 0
    while True:
        rid = ledger.reserve(worst_case(params["model"], size, params["max_tokens"]), what)
        try:
            r = client().messages.create(**params)
        except anthropic.APIStatusError as e:
            ledger.settle(rid, 0.0)  # an error response is not billed
            retry = e.status_code in (408, 409, 429) or e.status_code >= 500
            problem = f"HTTP {e.status_code}"
            limit = 6 if e.status_code in (429, 529) else 2
        except anthropic.APIConnectionError as e:  # may have been billed: the reservation stays
            retry, problem, limit = True, type(e).__name__, 2
        else:
            u = r.usage
            got = {"input": u.input_tokens, "write": u.cache_creation_input_tokens or 0,
                   "read": u.cache_read_input_tokens or 0, "output": u.output_tokens}
            usd = actual(params["model"], got)
            ledger.settle(rid, usd)
            usage.add(got, usd)
            return r
        failures += 1
        if not retry or failures > limit:
            raise ProviderError(problem)
        time.sleep(min(60, 4 * 2**failures))


@dataclass
class Agent:
    name: str
    tree: Path
    ledger: Ledger
    task: str
    system: str = SYSTEM
    extra_tools: dict[str, tuple[dict, Callable[[dict], str]]] = field(default_factory=dict)
    before_edit: Callable[[str], str | None] = lambda path: None  # may block; a text refuses the edit
    on_read: Callable[[str], object] = lambda path: None
    news: Callable[[], str] = lambda: ""  # shown with the next tool results
    usage: Usage = field(default_factory=Usage)
    messages: list = field(default_factory=list)
    log: list = field(default_factory=list)
    test_seconds: float = 0.0
    test_runs: int = 0

    def say(self, text: str) -> None:
        """Add to the user's side of the conversation; the history itself is never changed."""
        block = {"type": "text", "text": text}
        if self.messages and self.messages[-1]["role"] == "user":
            self.messages[-1]["content"].append(block)
        else:
            self.messages.append({"role": "user", "content": [block]})

    def work(self) -> None:
        """Run until the model ends its turn. Raises LimitReached, ProviderError or BudgetExceeded."""
        if not self.messages:
            self.say(self.task)
        while True:
            if self.usage.requests >= MAX_TURNS or self.usage.usd >= MAX_COST:
                raise LimitReached(f"{self.usage.requests} requests, {self.usage.usd:.4f} USD")
            r = request(self.ledger, self.usage, self.name, model=MODEL, max_tokens=MAX_TOKENS, system=self.system,
                        tools=TOOLS + [t for t, _ in self.extra_tools.values()], messages=self.messages,
                        output_config={"effort": EFFORT}, cache_control={"type": "ephemeral"})
            if r.stop_reason == "refusal":
                raise LimitReached("the model refused")
            self.messages.append({"role": "assistant", "content": r.content})
            calls = [b for b in r.content if b.type == "tool_use"]
            results = []
            for c in calls:
                if r.stop_reason != "tool_use":
                    text, bad = "Not run: the answer was cut off at the length limit. Use smaller steps.", True
                else:
                    text, bad = self._call(c.name, c.input)
                self.log.append({"tool": c.name, "input": _short(c.input), "error": bad, "result": text[:200]})
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": text, "is_error": bad})
            if results:
                self.messages.append({"role": "user", "content": results})
            news = self.news()
            if news:
                self.log.append({"news": news[:2000]})
                self.say(news)
            elif not results:
                if r.stop_reason == "max_tokens":
                    self.say("Your answer was cut off. Go on in smaller steps.")
                    continue
                return

    # ------------------------------------------------------------------ tools

    def _path(self, raw: str) -> Path:
        p = (self.tree / raw).resolve()
        root = self.tree.resolve()
        if not p.is_relative_to(root) or p == root:
            raise ValueError("the path is outside the repository")
        if p.relative_to(root).parts[0] in (".git", ".helix-state"):
            raise ValueError("this path is not part of the repository's files")
        return p

    def _files(self) -> list[str]:
        out = []
        for d, dirs, names in os.walk(self.tree):
            dirs[:] = sorted(x for x in dirs if x not in (".git", ".helix-state", "__pycache__", ".pytest_cache"))
            out += [os.path.relpath(os.path.join(d, n), self.tree) for n in sorted(names)
                    if n != ".git" and not n.endswith(".pyc") and not os.path.islink(os.path.join(d, n))]
        return out

    def _call(self, name: str, args: dict) -> tuple[str, bool]:
        try:
            if name in self.extra_tools:
                spec, fn = self.extra_tools[name]
            else:
                spec = next((t for t in TOOLS if t["name"] == name), None)
                fn = getattr(self, f"_do_{name}", None)
            if spec is None or fn is None:
                return f"unknown tool {name}", True
            schema = spec["input_schema"]
            if set(schema["required"]) - set(args) or set(args) - set(schema["properties"]):
                return f"wrong arguments; {name} takes {sorted(schema['properties'])}", True
            types = {"string": str, "integer": int, "array": list}
            for k, v in args.items():
                if not isinstance(v, types[schema["properties"][k]["type"]]):
                    return f"argument {k} has the wrong type", True
            text = fn(args)
            return (text if len(text) <= OUTPUT_LIMIT else text[: OUTPUT_LIMIT // 2] + "\n[...]\n" + text[-OUTPUT_LIMIT // 2 :]), False
        except (ValueError, OSError, UnicodeDecodeError) as e:
            return f"{type(e).__name__}: {str(e).replace(str(self.tree), '')}", True

    def _do_list_files(self, a: dict) -> str:
        return "\n".join(self._files())

    def _do_read_file(self, a: dict) -> str:
        p = self._path(a["path"])
        lines = p.read_text().splitlines(keepends=True)
        self.on_read(p.relative_to(self.tree.resolve()).as_posix())
        start = max(1, a.get("start", 1))
        return "".join(lines[start - 1 : a.get("end", start + 299)]) or "(nothing there)"

    def _do_search(self, a: dict) -> str:
        if not a["text"].strip():
            raise ValueError("give a text to search for")
        hits = []
        for f in self._files():
            try:
                for n, line in enumerate((self.tree / f).read_text().splitlines(), 1):
                    if a["text"] in line:
                        hits.append(f"{f}:{n}: {line.strip()[:160]}")
            except UnicodeDecodeError:
                continue
        return "\n".join(hits[:60]) + (f"\n({len(hits) - 60} more)" if len(hits) > 60 else "") or "no matches"

    def _guard(self, path: str) -> Path:
        p = self._path(path)
        if refusal := self.before_edit(p.relative_to(self.tree.resolve()).as_posix()):
            raise ValueError(refusal)
        return p

    def _do_edit_file(self, a: dict) -> str:
        p = self._guard(a["path"])
        text = p.read_text()
        if not a["old"] or text.count(a["old"]) != 1:
            raise ValueError(f"the old text occurs {text.count(a['old']) if a['old'] else 0} times, it must occur once")
        p.write_text(text.replace(a["old"], a["new"]))
        return "edited"

    def _do_write_file(self, a: dict) -> str:
        p = self._guard(a["path"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(a["content"])
        return "written"

    def _do_delete_file(self, a: dict) -> str:
        self._guard(a["path"]).unlink()
        return "deleted"

    def _do_run_tests(self, a: dict) -> str:
        targets = a.get("paths") or []
        if any(not isinstance(t, str) or t.startswith("-") for t in targets):
            raise ValueError("give paths of test files")
        for t in targets:
            self._path(t.split("::")[0])
        with directory_box(self.tree) as box:
            r = pytest_in(box, targets, timeout=120)
        self.test_seconds += r.seconds
        self.test_runs += 1
        return brief(r.tail.replace(str(box), ""), TEST_LIMIT) or "no output"


def _short(args: dict) -> dict:
    return {k: v[:120] if isinstance(v, str) else v for k, v in args.items()}


