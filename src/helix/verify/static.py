"""Static checks on a merged Python tree: syntax, imports that no longer resolve, calls that no longer bind.

Only certain cases are reported; anything dynamic is skipped. Where possible an issue carries an
executable check, so the verifier can confirm it by running it. Files are read as Git blobs and parsed,
never imported.
"""

from __future__ import annotations

import ast
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field

from .trees import Trees

_Func = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Issue:
    path: str
    detail: str
    check: str | None = field(default=None, compare=False)  # pytest source that fails while the issue is real
    line: int = field(default=0, compare=False)

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.detail}"


def module_names(path: str, roots: list[str]) -> list[str]:
    """Dotted names a file can be imported as, most specific source root first."""
    if not path.endswith(".py"):
        return []
    out = []
    for root in sorted({"", "src", *roots}, key=len, reverse=True):
        prefix = root.strip("/") + "/" if root.strip("/") else ""
        if path.startswith(prefix):
            name = path[len(prefix) : -3].replace("/", ".").removesuffix(".__init__")
            if name and name != "__init__" and all(p.isidentifier() for p in name.split(".")):
                out.append(name)
    return out


def _catches_import_error(node: ast.Try) -> bool:
    for h in node.handlers:
        names = [h.type] if not isinstance(h.type, ast.Tuple) else h.type.elts
        if any(n is None or getattr(n, "id", "") in ("ImportError", "ModuleNotFoundError", "Exception") for n in names):
            return True
    return False


@dataclass
class _Module:
    path: str
    tree: ast.Module
    names: set[str] = field(default_factory=set)
    dynamic: bool = False
    defs: dict[str, ast.AST | None] = field(default_factory=dict)  # None when bound more than once
    imports: dict[str, tuple[int, str, str | None]] = field(default_factory=dict)  # alias -> level, module, name
    uses: list[tuple[int, int, str, str | None]] = field(default_factory=list)  # line, level, module, name
    calls: list[ast.Call] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._bindings(self.tree.body)
        self._visit(self.tree, frozenset(), False)
        self.dynamic |= "__getattr__" in self.names

    def _bind(self, name: str, value: ast.AST | None = None) -> None:
        self.defs[name] = None if name in self.names else value
        self.names.add(name)

    def _bindings(self, body: list[ast.stmt]) -> None:
        for st in body:
            if isinstance(st, (*_Func, ast.ClassDef)):
                self._bind(st.name, st)
                continue
            if isinstance(st, (ast.Import, ast.ImportFrom)):
                for a in st.names:
                    if a.name == "*":
                        self.dynamic = True
                        continue
                    alias = a.asname or a.name.split(".")[0]
                    # "import a.b" repeated for several submodules binds the same name; that is harmless.
                    self.names.add(alias)
                    if isinstance(st, ast.ImportFrom):
                        self.imports[alias] = (st.level, st.module or "", a.name)
                    elif a.asname or "." not in a.name:
                        self.imports[alias] = (0, a.name, None)
                continue
            for child in ast.iter_child_nodes(st):
                if isinstance(child, ast.expr):
                    for n in ast.walk(child):
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                            self._bind(n.id)
                elif isinstance(child, ast.withitem) and child.optional_vars:
                    for n in ast.walk(child.optional_vars):
                        if isinstance(n, ast.Name):
                            self._bind(n.id)
            for part in ("body", "orelse", "finalbody"):
                self._bindings(getattr(st, part, []))
            for h in [*getattr(st, "handlers", []), *getattr(st, "cases", [])]:
                self._bindings(h.body)

    def _visit(self, node: ast.AST, local: frozenset[str], guarded: bool) -> None:
        if isinstance(node, (*_Func, ast.Lambda)):
            args = node.args
            bound = {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg] if a}
            for n in ast.walk(node):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                    bound.add(n.id)
                elif isinstance(n, (*_Func, ast.ClassDef)) and n is not node:
                    bound.add(n.name)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    bound |= {(a.asname or a.name).split(".")[0] for a in n.names}
                elif isinstance(n, ast.Global):
                    self.names |= set(n.names)
                    self.defs.update(dict.fromkeys(n.names))
            local = local | bound
        elif isinstance(node, ast.Try):
            guarded |= _catches_import_error(node)
        elif isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test):
            guarded = True
        elif isinstance(node, ast.With) and "raises" in ast.dump(node.items[0].context_expr):
            guarded = True  # pytest.raises: failing is the point
        elif isinstance(node, ast.Import) and not guarded:
            self.uses += [(node.lineno, 0, a.name, None) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not guarded:
            self.uses += [(node.lineno, node.level, node.module or "", a.name) for a in node.names]
        elif isinstance(node, ast.Call) and not guarded:
            root = node.func.value if isinstance(node.func, ast.Attribute) else node.func
            if isinstance(root, ast.Name) and root.id not in local:
                self.calls.append(node)
        elif isinstance(node, ast.Name) and node.id == "globals":
            self.dynamic = True
        for child in ast.iter_child_nodes(node):
            self._visit(child, local, guarded)


def _tail(dec: ast.AST) -> str:
    dec = dec.func if isinstance(dec, ast.Call) else dec
    return dec.attr if isinstance(dec, ast.Attribute) else getattr(dec, "id", "")


def _parameters(node: ast.AST | None) -> ast.arguments | None:
    """What a call to this definition must bind to, or None when that is not certain."""
    if isinstance(node, _Func):
        return None if node.decorator_list else node.args
    if not isinstance(node, ast.ClassDef) or node.keywords or any(_tail(b) != "object" for b in node.bases):
        return None
    if not node.decorator_list:
        methods = [n for n in node.body if isinstance(n, _Func)]
        if any(m.name == "__new__" for m in methods):
            return None
        init = [m for m in methods if m.name == "__init__"]
        if len(init) != 1 or init[0].decorator_list:
            return None
        a = init[0].args
        rest = {"posonlyargs": a.posonlyargs[1:], "args": a.args if a.posonlyargs else a.args[1:]}
        return ast.arguments(**rest, vararg=a.vararg, kwonlyargs=a.kwonlyargs, kw_defaults=a.kw_defaults,
                             kwarg=a.kwarg, defaults=a.defaults)  # fmt: skip
    dec = node.decorator_list[0]
    if len(node.decorator_list) > 1 or _tail(dec) != "dataclass":
        return None
    if isinstance(dec, ast.Call) and any(k.arg in (None, "init", "kw_only") for k in dec.keywords):
        return None
    if any(isinstance(n, _Func) and n.name == "__init__" for n in node.body):
        return None
    args, defaults = [], []
    for st in node.body:
        if not isinstance(st, ast.AnnAssign) or not isinstance(st.target, ast.Name):
            continue
        kind = ast.dump(st.annotation)
        if "KW_ONLY" in kind or "InitVar" in kind:
            return None
        if "ClassVar" in kind:
            continue
        value = st.value
        if isinstance(value, ast.Call) and _tail(value) == "field":
            keys = {k.arg for k in value.keywords}
            if keys & {"init", "kw_only", None}:
                return None
            value = value if keys & {"default", "default_factory"} else None
        args.append(ast.arg(st.target.id))
        if value is not None:
            defaults.append(value)
    return ast.arguments(posonlyargs=[], args=args, vararg=None, kwonlyargs=[], kw_defaults=[], kwarg=None,
                         defaults=defaults)  # fmt: skip


def bind_error(args: ast.arguments, positional: int, keywords: list[str]) -> str | None:
    """The TypeError a call would raise, or None if it binds."""
    pos = [a.arg for a in [*args.posonlyargs, *args.args]]
    if positional > len(pos) and not args.vararg:
        return f"takes {len(pos)} positional arguments but {positional} were given"
    given, by_name = set(pos[:positional]), {a.arg for a in [*args.args, *args.kwonlyargs]}
    for k in keywords:
        if k in given and k in by_name:
            return f"got multiple values for argument {k!r}"
        if k not in by_name and not args.kwarg:
            return f"got an unexpected keyword argument {k!r}"
        given.add(k)
    required = pos[: len(pos) - len(args.defaults)]
    required += [a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is None]
    missing = [r for r in required if r not in given]
    return f"missing required argument {', '.join(map(repr, missing))}" if missing else None


class StaticChecker:
    def __init__(self, trees: Trees, roots: list[str]):
        self.trees, self.roots = trees, roots
        self._parsed: dict[tuple[str, str], _Module | SyntaxError] = {}

    def check(self, commits: dict[str, str]) -> dict[str, set[Issue]]:
        """Issues per labelled commit, looking at files that changed in any of them and at files that
        mention a changed module. Compare the sets to see which commit introduced an issue."""
        files = {label: {p: s for p, s in self.trees.files(c).items() if p.endswith(".py")} for label, c in commits.items()}
        first = next(iter(files.values()))
        changed = {p for f in files.values() for p in f.keys() | first.keys() if f.get(p) != first.get(p)}
        if not changed:
            return {label: set() for label in files}
        self._blobs = self.trees.blobs([s for f in files.values() for s in f.values()])
        words = {(p[:-12] if p.endswith("/__init__.py") else p[:-3]).rsplit("/", 1)[-1].encode() for p in changed}
        out = {}
        for label, tree in files.items():
            index: dict[str, str] = {}
            for p in sorted(tree):
                for name in module_names(p, self.roots):
                    index.setdefault(name, p)
            look = [p for p in tree if p in changed or any(w in self._blobs[tree[p]] for w in words)]
            out[label] = {i for p in look for i in self._file(p, tree, index)}
        self._blobs = {}
        return out

    def open(self, commit: str) -> tuple[dict[str, str], dict[str, str]]:
        """(path -> blob, module name -> path) of one commit, with its files ready for ``_load``."""
        tree = {p: s for p, s in self.trees.files(commit).items() if p.endswith(".py")}
        self._blobs = self.trees.blobs(list(tree.values()))
        index: dict[str, str] = {}
        for p in sorted(tree):
            for name in module_names(p, self.roots):
                index.setdefault(name, p)
        return tree, index

    def _load(self, path: str, tree: dict[str, str]) -> _Module | SyntaxError:
        key = (path, tree[path])
        if key not in self._parsed:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    self._parsed[key] = _Module(path, ast.parse(self._blobs[tree[path]]))
            except SyntaxError as e:
                self._parsed[key] = e
            except (ValueError, RecursionError, MemoryError) as e:
                self._parsed[key] = SyntaxError(str(e) or type(e).__name__)
        return self._parsed[key]

    @staticmethod
    def _absolute(path: str, level: int, module: str, index: dict[str, str]) -> Iterator[str]:
        """Candidate absolute names of an import written in ``path``."""
        if not level:
            yield module
            return
        for name, p in index.items():
            if p == path:
                parts = name.split(".")
                cut = len(parts) - level + path.endswith("/__init__.py")
                if cut > 0:
                    yield ".".join([*parts[:cut], *([module] if module else [])])

    def _module(self, path: str, level: int, module: str, index: dict[str, str]) -> str | None:
        return next((m for m in self._absolute(path, level, module, index) if m in index), None)

    def _is_package(self, name: str, index: dict[str, str]) -> bool:
        return any(m.startswith(name + ".") for m in index)

    def _definition(self, module: str, name: str, tree, index, depth=5) -> ast.AST | None:
        """Follow re-exports to a function or class definition."""
        mod = self._load(index[module], tree)
        if isinstance(mod, SyntaxError) or not depth:
            return None
        if name in mod.imports and name not in mod.defs:
            level, source, original = mod.imports[name]
            found = self._module(mod.path, level, source, index)
            return self._definition(found, original, tree, index, depth - 1) if found and original else None
        return mod.defs.get(name)

    def _file(self, path: str, tree: dict[str, str], index: dict[str, str]) -> Iterator[Issue]:
        mod = self._load(path, tree)
        if isinstance(mod, SyntaxError):
            check = f"def test_parses():\n    with open({path!r}, 'rb') as f:\n        compile(f.read(), {path!r}, 'exec')\n"
            yield Issue(path, f"syntax error: {mod.msg}", check, mod.lineno or 0)
            return
        for line, level, module, name in mod.uses:
            found = self._module(path, level, module, index)
            absolute = found or next(self._absolute(path, level, module, index), None)
            if not absolute:
                continue
            statement = f"from {absolute} import {name}" if name else f"import {absolute}"
            check = f"def test_import():\n    {statement}\n"
            if not found:
                # Only a module missing from a package that lives in this repository is our business.
                parent = absolute.rpartition(".")[0]
                if parent and parent in index and not self._is_package(absolute, index):
                    yield Issue(path, f"imports missing module {absolute}", check, line)
                continue
            if not name or name == "*" or f"{found}.{name}" in index or self._is_package(f"{found}.{name}", index):
                continue
            target = self._load(index[found], tree)
            if isinstance(target, SyntaxError) or target.dynamic or name in target.names:
                continue
            yield Issue(path, f"imports {name}, which {found} does not define", check, line)
        for call in mod.calls:
            yield from self._call(mod, call, tree, index)

    def _call(self, mod: _Module, call: ast.Call, tree, index) -> Iterator[Issue]:
        f, target = call.func, None
        if isinstance(f, ast.Name):
            own = next((m for m, p in index.items() if p == mod.path), None)
            if f.id in mod.imports and f.id not in mod.defs:
                level, source, original = mod.imports[f.id]
                target = (self._module(mod.path, level, source, index), original)
            elif own:
                target = (own, f.id)
        elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id not in mod.defs:
            level, source, original = mod.imports.get(f.value.id, (0, "", None))
            joined = f"{source}.{original}" if original and source else original or source
            target = (self._module(mod.path, level, joined, index), f.attr)
        module, name = target or (None, None)
        if not module or not name:
            return
        if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
            return
        args = _parameters(self._definition(module, name, tree, index))
        keywords = [k.arg for k in call.keywords if k.arg]
        error = bind_error(args, len(call.args), keywords) if args else None
        if error:
            check = (
                f"def test_call_binds():\n    import inspect\n    from {module} import {name}\n"
                f"    inspect.signature({name}).bind(*[None] * {len(call.args)}, **dict.fromkeys({keywords!r}))\n"
            )
            yield Issue(mod.path, f"call to {module}.{name}() {error}", check, call.lineno)
