"""No behaviour-changing edit may leave the diff empty.

Edits are made to tokens, blindly, so the test does not know what the engine looks at. Whether an edit
matters is decided by something other than the engine: Python's own ``ast`` for Python, and for
TypeScript a list of token replacements that always mean something else.
"""

from __future__ import annotations

import ast
import hashlib
import io
import random
import re
import tokenize

import pytest
import tree_sitter_typescript
from tree_sitter import Language, Parser

from helix.core.store import Store
from helix.genome.engine import GenomeEngine

SIDE = {
    "v1.py": "def calc(x): return 1\ndef other(x): return 3\nclass Base: pass\n",
    "v2.py": "def calc(x): return 2\ndef other(x): return 4\nclass Base: pass\n",
    "v1.ts": "export const calc = (x: number) => 1; export const other = 2; export class Base {}\n",
    "v2.ts": "export const calc = (x: number) => 2; export const other = 3; export class Base {}\n",
}

PYTHON = '''"""Doc."""
from __future__ import annotations
import os as o, sys as s
import v1
from v1 import calc, other as oth
from v2 import *
try:
    from v1 import Base
except ImportError:
    from v2 import Base
from dataclasses import dataclass, field

__all__ = ["head", "Point"]
LIMIT = 30
NAMES = {"a": [1, 2.5], "b": (3,)}
first, second = 1, 2
if o.environ.get("X"):
    LIMIT = 40
else:
    s.path.append("lib")

def head(xs, n=2, *rest, flag: bool = False, **kw) -> list:
    """Doc of head."""
    from v2 import calc as inner
    global LIMIT
    a = xs[:n]
    b = xs[n:]
    c = xs[::2] + xs[1:n, ...]
    d = xs[n,]
    if a and not b or flag:
        return [inner(i) for i in c if i > 1]
    elif n == 3 is None:
        raise ValueError(f"bad\\t{n!r} of {len(xs):>{n}} {{x}}")
    for i, (x, y) in enumerate(d):
        x += y
        if x: break
        continue
    else:
        del d
    while n < 10: n = n + 1
    with open("f", mode="rb") as fh, open("g"):
        assert fh.read(1), "empty"
    try:
        yield calc(1, *rest, k=oth, **kw)
    except (KeyError, OSError) as e:
        LIMIT = -1
    finally:
        pass
    return lambda q, *w: q @ w if q else ~n

@dataclass(frozen=True, order=False)
class Point(Base):
    """Doc."""
    x: int = 0
    y: "str" = field(default="a", repr=False)
    COUNT = 3

    @property
    def size(self): return self.x ** 2 // 3

    @staticmethod
    def make(a, /, b, *, c=None):
        t = b"raw" b"z" if 0 else r"\\d"
        return Point(a, y=b)

    async def go(self):
        async with self.y as z:
            await z.run(self.x, self.y)
        match z:
            case Point(x=1) | None if self.x: return {**z}
            case [1, *_]: return {1, 2}
        print(f"grant {self.x}" "tail")

@o.app.get("/x", dependencies=[calc], status_code=201)
@oth
def route(q: int = 1): return q
'''

TYPESCRIPT = '''import { calc, other as oth } from "./v1";
import Def, * as all from "./v2";
import "./v1";
export { calc as again } from "./v1";
export * from "./v2";

export const LIMIT = 30;
const table: Record<string, number> = { a: 1, "b-c": 2, [LIMIT]: 3, ...all };
let state = [1, , 2];
export interface Shape { readonly id: number; name?: string; area(x: number): number; }
export type Kind = "a" | "b" | Shape["id"];
export type Box<T extends Shape> = { value: T; more: T[] };
export enum Color { Red, Green = 5 }

export function head(xs: number[], n = 2, { flag }: { flag: boolean } = { flag: true }, ...rest: string[]): number[] {
  const a = xs.slice(0, n), b = xs[n];
  for (let i = 0; i < n; i++) { if (i === 3) continue; else break; }
  for (const x of xs) state.push(x);
  while (n > 0) n -= 1;
  try { oth(a, ...rest); } catch (e) { throw new Error(`bad ${n} of ${b}\\n`); } finally { n = 0; }
  switch (n) { case 1: return a; default: return [-n, +b]; }
}

export const pick = async (k: Kind, cb?: (x: number) => void) => (k === "a" ? await calc(1) : cb?.(2) ?? !k);

@sealed({ deep: true })
export abstract class Point extends Def<Shape> implements Shape {
  private static count = 1;
  protected x: number = 3;
  readonly tag = /ab+/g;
  constructor(private repo: Shape, public id: number) { super(repo); this.x = id; }
  get size(): number { return this.x * 2; }
  @log("m") private async go(a: string) { return typeof a !== "string" && delete table.a; }
  abstract area(x: number): number;
}
if (LIMIT > 3) { state = []; }
export default pick;
'''


class Lab:
    """Snapshots of file contents without commits."""

    def __init__(self, root):
        import subprocess

        subprocess.run(["git", "init", "-q", str(root)], check=True)
        self.e = GenomeEngine(root, Store())

    def snap(self, files: dict[str, str]):
        blobs = {hashlib.sha1(p.encode() + t.encode()).hexdigest(): t.encode() for p, t in files.items()}
        tree = {p: hashlib.sha1(p.encode() + t.encode()).hexdigest() for p, t in files.items()}
        return self.e._build("lab", dict(sorted(tree.items())), blobs)

    def changes(self, path: str, before: str, after: str):
        a, b = (self.snap({**SIDE, path: t}) for t in (before, after))
        return [c for c in self.e.diff(a, b).changes if c.symbol_id.split("::")[0] == path]


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    return Lab(tmp_path_factory.mktemp("lab"))


def meaning(src: str) -> str | None:
    """The program as Python sees it, without docstrings; None if it is not a program."""
    try:
        tree = ast.parse(src)
        compile(src, "m", "exec", dont_inherit=True)
    except (SyntaxError, ValueError):
        return None
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(n, False) is not None:
            n.body = n.body[1:] or [ast.Pass()]
        if hasattr(n, "body") and isinstance(n.body, list):  # "pass" next to other statements does nothing
            n.body = [x for x in n.body if not isinstance(x, ast.Pass)] or [ast.Pass()]
        if hasattr(n, "kind"):
            n.kind = None
    return ast.dump(tree)


SWAPS = {"+": "-", "-": "+", "*": "/", "**": "*", "//": "/", "==": "!=", "<": "<=", ">": ">=", "and": "or", "or": "and", "+=": "-=", "@": "*",
         "True": "False", "False": "True", "None": "0", "is": "==", "break": "continue", "continue": "break", "~": "-", "!r": "!s", "|": "&"}  # fmt: skip


def python_edits(src: str):
    """Every token replaced, deleted, doubled and exchanged with its neighbour."""
    lines = [0]
    for ln in src.splitlines(keepends=True):
        lines.append(lines[-1] + len(ln))
    toks = [(lines[t.start[0] - 1] + t.start[1], lines[t.end[0] - 1] + t.end[1], t) for t in tokenize.generate_tokens(io.StringIO(src).readline)
            if t.string.strip() and t.type != tokenize.COMMENT]  # fmt: skip
    for i, (a, b, t) in enumerate(toks):
        text = src[a:b]
        news = {"", text + " " + text}
        if t.type == tokenize.NAME:
            news |= {SWAPS.get(text, text + "_"), "v2" if text == "v1" else "v1"}
        elif t.type == tokenize.NUMBER:
            news |= {text + "1"}
        elif t.type == tokenize.STRING:
            news |= {text[:-1] + "z" + text[-1], "b" + text}
        elif t.type == getattr(tokenize, "FSTRING_MIDDLE", -1):
            news |= {text + "z", "z" + text}
        elif text in SWAPS:
            news |= {SWAPS[text]}
        for new in news:
            yield f"{text!r} -> {new!r}", src[:a] + new + src[b:]
        if i + 1 < len(toks):
            c, d, _ = toks[i + 1]
            yield f"{text!r} <-> {src[c:d]!r}", src[:a] + src[c:d] + src[b:c] + " " + text + src[d:]
    rows = src.splitlines(keepends=True)
    for i in range(len(rows)):
        yield f"line {i + 1} removed", "".join(rows[:i] + rows[i + 1 :])
        yield f"line {i + 1} exchanged", "".join(rows[:i] + rows[i + 1 : i + 2] + rows[i : i + 1] + rows[i + 2 :])
        yield f"line {i + 1} moved out", "".join(rows[:i] + [re.sub(r"^    ", "", rows[i])] + rows[i + 1 :])


def sample(edits: list, n: int, seed: int) -> list:
    return edits if len(edits) <= n else random.Random(seed).sample(edits, n)


def test_every_python_edit_that_changes_the_program_is_reported(lab):
    want = meaning(PYTHON)
    seen, edits = set(), []
    for what, new in python_edits(PYTHON):
        m = meaning(new)
        if m is not None and m != want and m not in seen:
            seen.add(m)
            edits.append((what, new))
    assert len(edits) > 500
    before = lab.snap({**SIDE, "m.py": PYTHON})
    silent = []
    for what, new in sample(edits, 350, 1):
        d = lab.e.diff(before, lab.snap({**SIDE, "m.py": new}))
        if not any(c.symbol_id.split("::")[0] == "m.py" for c in d.changes):
            silent.append((what, new))
    rows = PYTHON.splitlines()
    for what, _ in silent:  # two definitions that do not use each other may change places
        m = re.fullmatch(r"line (\d+) exchanged", what)
        assert m, what
        one, two = (rows[int(m.group(1)) + k].strip() for k in (-1, 0))
        assert re.match(r"(\w+(, \w+)*(: \S+)? = |$)", one) and re.match(r"(\w+(, \w+)*(: \S+)? = |$)", two), what
        assert not set(re.findall(r"\w+", one.split("=")[0])) & set(re.findall(r"\w+", two)), what


TS_SWAPS = {"+": "-", "-": "+", "*": "/", "===": "!==", "!==": "===", "<": "<=", ">": ">=", "&&": "||", "??": "||", "?.": ".", "++": "--", "+=": "-=", "-=": "+=",
            "true": "false", "private": "protected", "protected": "private", "const": "let", "let": "var", "break": "continue", "continue": "break",
            "of": "in", "typeof": "void", "delete": "void", "|": "&", "!": "-"}  # fmt: skip
TS_REMOVE = {"private", "protected", "readonly", "static", "async", "await", "export", "abstract", "?", "default", "get", "...", "typeof", "!", "extends", "return"}


def typescript_edits(src: str):
    parser = Parser(Language(tree_sitter_typescript.language_typescript()))
    leaves, todo = [], [parser.parse(src.encode()).root_node]
    while todo:
        n = todo.pop()
        if n.type in ("comment",):
            continue
        if n.children:
            todo += n.children
        else:
            leaves.append((n.start_byte, n.end_byte, n.type))
    for a, b, ty in sorted(leaves):
        text = src[a:b]
        news = set()
        if ty.endswith("identifier") or ty == "predefined_type":
            news = {text + "_"}
        elif ty in ("number", "string_fragment", "regex_pattern", "regex_flags"):
            news = {text + "1"} if ty != "regex_flags" else {"i"}
        if text in TS_SWAPS:
            news.add(TS_SWAPS[text])
        if text in TS_REMOVE:
            news.add("")
        for new in news:
            out = src[:a] + new + src[b:]
            if not parser.parse(out.encode()).root_node.has_error:
                yield f"{text!r} -> {new!r} at {a}", out


def test_every_typescript_edit_that_changes_the_program_is_reported(lab):
    edits = list(typescript_edits(TYPESCRIPT))
    assert len(edits) > 200
    before = lab.snap({**SIDE, "m.ts": TYPESCRIPT})
    assert not before.errors
    silent = []
    for what, new in sample(edits, 200, 1):
        d = lab.e.diff(before, lab.snap({**SIDE, "m.ts": new}))
        if not any(c.symbol_id.split("::")[0] == "m.ts" for c in d.changes):
            silent.append(what)
    assert silent == []


# What the correctness review found silent, one by one.
REVIEW = [
    ("m.py", "def f(x, n): return x[:n]\n", "def f(x, n): return x[n:]\n"),
    ("m.py", "def f(x): return x[::2]\n", "def f(x): return x[:2]\n"),
    ("m.py", "def f(x, a): return x[a]\n", "def f(x, a): return x[a,]\n"),
    ("m.py", "def f(x): return f'grant\\t{x}'\n", "def f(x): return f'revoke\\t{x}'\n"),
    ("m.py", "def f(x, w): return f'{x:>{w}}'\n", "def f(x, w): return f'{x:<{w}}'\n"),
    ("m.py", "from v1 import calc\ndef f(x): return calc(x)\n", "from v2 import calc\ndef f(x): return calc(x)\n"),
    ("m.py", "import v1 as f, v2 as g\ndef h(): return f.calc(g)\n", "import v2 as f, v1 as g\ndef h(): return f.calc(g)\n"),
    ("m.py", "def f(x):\n    from v1 import calc\n    return calc(x)\n", "def f(x):\n    from v2 import calc\n    return calc(x)\n"),
    ("m.py", "from v1 import calc\n", "\n"),
    ("m.py", "@dataclass\nclass A:\n    x: int\n", "@dataclass(frozen=True)\nclass A:\n    x: int\n"),
    ("m.py", "@dataclass\nclass A:\n    x: int\n", "@dataclass(kw_only=True)\nclass A:\n    x: int\n"),
    ("m.py", "@pytest.fixture\ndef a(): return 1\n", "@pytest.fixture(scope='session')\ndef a(): return 1\n"),
    ("m.py", "@app.get('/x', dependencies=[adm])\ndef a(): return 1\n", "@app.get('/x')\ndef a(): return 1\n"),
    ("m.py", "@app.get('/x', status_code=200)\ndef a(): return 1\n", "@app.get('/x', status_code=201)\ndef a(): return 1\n"),
    ("m.ts", "import {calc} from './v1'\nexport function f() { return calc(1) }\n", "import {calc} from './v2'\nexport function f() { return calc(1) }\n"),
    ("m.ts", "export function a() { return 1 }\n", "function a() { return 1 }\n"),
    ("m.ts", "function a() { return 1 }\nfunction b() { return 1 }\nexport {a, b}\n", "function a() { return 1 }\nfunction b() { return 1 }\nexport {b}\n"),
    ("m.ts", "export * from './v1'\nexport const x = 1\n", "export const x = 1\n"),
    ("m.js", "function a() { return 1 }\nfunction b() { return 1 }\nmodule.exports = {a, b}\n", "function a() { return 1 }\nfunction b() { return 1 }\nmodule.exports = {a}\n"),
    ("m.ts", "export class A { go() { return 1 } }\n", "export class A { private go() { return 1 } }\n"),
    ("m.ts", "export class A { x: number = 1 }\n", "export class A { readonly x: number = 1 }\n"),
    ("m.ts", "@dec class A { go() { return 1 } }\n", "class A { go() { return 1 } }\n"),
]  # fmt: skip


@pytest.mark.parametrize("path,before,after", REVIEW)
def test_edits_that_used_to_be_silent(lab, path, before, after):
    assert lab.changes(path, before, after)
    assert lab.changes(path, after, before)


def test_order_counts_where_one_definition_uses_another(lab):
    [c] = lab.changes("m.py", "X = 1\nY = X + 1\nX = 3\n", "X = 1\nX = 3\nY = X + 1\n")
    assert c.symbol_id == "m.py::Y"
    assert lab.changes("m.py", "from v1 import Base\nBase.x = 1\nY = Base.x\n", "from v1 import Base\nY = Base.x\nBase.x = 1\n")
    assert lab.changes("m.ts", "let x = [1];\nx.push(2);\nconst y = x.length;\n", "let x = [1];\nconst y = x.length;\nx.push(2);\n")
    [c] = lab.changes("m.py", "def f(): return 1\nY = f()\n", "Y = f()\ndef f(): return 1\n")
    assert c.symbol_id == "m.py::Y" and "another order" in c.detail
    assert lab.changes("m.py", "def f(): return g()\ndef g(): return 1\n", "def g(): return 1\ndef f(): return g()\n") == []


def test_a_repointed_import_marks_its_users(lab):
    src = "from v1 import calc, other\ndef f(x): return calc(x)\ndef g(x): return other(x)\ndef h(calc): return calc(1)\n"
    got = {c.symbol_id: c.detail for c in lab.changes("m.py", src, src.replace("import calc, other", "import other").replace("def f", "from v2 import calc\ndef f", 1))}
    assert set(got) == {"m.py", "m.py::f"}
    assert "v2.py::calc instead of v1.py::calc" in got["m.py::f"]


def test_a_lost_reexport_breaks_importers(repo):
    a = repo.commit({"p/__init__.py": "from .x import go\n", "p/x.py": "def go(): return 1\n", "u.py": "from p import go\ngo()\n"})
    b = repo.commit({"p/__init__.py": "\n"})
    c = repo.engine.diff(a, b).changes[0]
    assert (c.symbol_id, c.kind.value, c.breaking) == ("p/__init__.py", "signature", True)
    assert "u.py" in c.detail


def test_the_safety_net_works_without_the_canonical_form(lab, monkeypatch):
    """If canon() misses something new, the change is still reported, on the right symbol."""
    from helix.genome.analyzers import base

    real = base.Doc.canon
    monkeypatch.setattr(base.Doc, "canon", lambda self, t, out, field=None: real(self, t, out, field) if t.type != "slice" else 0)
    monkeypatch.setattr(lab.e, "_cached", lambda key, keep=lab.e._cached: keep(key) if key in lab.e._facts else None)
    [c] = lab.changes("m.py", "def f(p, n): return p[:n]\n", "def f(p, n): return p[n:]\n")
    assert c.symbol_id == "m.py::f" and "not classified" in c.detail


FORMATTING = [
    ("m.py", "def f(a, b):\n    return f'x{a}', any(x for x in b), 'ab'\n", 'def f(\n    a,\n    b,\n):\n    # why\n    return (f"x{a}", any((x for x in b)), "a" "b",)\n'),
    ("m.py", "import os\nX = [1, 2]\n", "import os  # c\n\n\nX = [\n    1,\n    2,\n]\n"),
    ("m.ts", "export const f = (a) => { return a.b(1, 2) }\n", "export const f = a => {\n  // c\n  return (a.b(\n    1,\n    2,\n  ));\n};\n"),
    ("m.ts", "export interface A { x: number, y: string }\n", "export interface A {\n  y: string;\n  x: number;\n}\n"),
]


@pytest.mark.parametrize("path,before,after", FORMATTING)
def test_formatting_is_not_a_change(lab, path, before, after):
    assert lab.changes(path, before, after) == []
