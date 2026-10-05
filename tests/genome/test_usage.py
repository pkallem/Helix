"""How the result of a call is used: attrs.calls[*]["result"]."""

import pytest


def result(repo, path, body, target="load"):
    if path.endswith(".py"):
        src = "def load(): return 1\nasync def aload(): return 1\n" + body
    else:
        src = "export function load(): any { return 1 }\nexport async function aload(): Promise<any> { return 1 }\n" + body
    s = repo.commit({path: src})
    calls = [c for e in s.edges if e.kind.value == "calls" and e.dst == f"{path}::{target}" and e.src.endswith("::f") for c in e.attrs["calls"]]
    assert len(calls) == 1, calls
    return calls[0]


@pytest.mark.parametrize("body,want", [
    ("load()", ["discarded"]), ("return load()", ["returned"]), ("print(load())", ["other"]),
    ("if load(): pass", ["truthiness"]), ("while not load(): pass", ["truthiness"]), ("x = 1 if load() else 2", ["truthiness"]), ("assert load()", ["truthiness"]),
    ("return load() is None", ["none_check"]), ("return load() == 3", ["other"]), ("return bool(load())", ["truthiness"]),
    ("for x in load(): pass", ["iterated"]), ("return [x for x in load()]", ["iterated"]), ("a, b = load()", ["iterated"]), ("print(*load())", ["iterated"]),
    ("return load().name", ["attribute"]), ("return load()[0]", ["subscript"]),
    ("r = load()\n    if r is not None:\n        return r.name", ["attribute", "none_check"]),
    ("r = load()\n    return r", ["returned"]), ("r = load()", ["discarded"]),
    ("r = load()\n    def g(): return r\n    g()", ["other"]), ("r = 0\n    r = load()\n    return r", ["other", "returned"]),
    ("if (r := load()): return r[0]", ["subscript", "truthiness"]),
])  # fmt: skip
def test_python(repo, body, want):
    assert result(repo, "m.py", f"def f():\n    {body}\n")["result"] == want


@pytest.mark.parametrize("body,want", [
    ("load();", ["discarded"]), ("void load();", ["discarded"]), ("return load();", ["returned"]), ("g(load());", ["other"]),
    ("if (load()) {}", ["truthiness"]), ("return !load();", ["truthiness"]), ("load() && g(1);", ["truthiness"]), ("return load() ? 1 : 2;", ["truthiness"]),
    ("return load() === null;", ["none_check"]), ("return load() ?? 3;", ["none_check"]), ("return load()?.name;", ["attribute", "none_check"]),
    ("for (const x of load()) {}", ["iterated"]), ("return [...load()];", ["iterated"]), ("const [a] = load();", ["iterated"]), ("const { a } = load();", ["attribute"]),
    ("const r = load(); if (r == undefined) return; return r.name;", ["attribute", "none_check"]), ("return (load() as any)!.name;", ["attribute"]),
])  # fmt: skip
def test_typescript(repo, body, want):
    assert result(repo, "m.ts", f"declare function g(x: any): void;\nexport function f() {{ {body} }}\n")["result"] == want


def test_details(repo):
    c = result(repo, "m.py", "async def f():\n    r = await aload()\n    r.save()\n    return r.name\n", "aload")
    assert c == {"line": 4, "args": 0, "kwargs": [], "star": False, "result": ["attribute"], "result_members": ["name", "save"], "result_via": "r", "awaited": True}
    c = result(repo, "m.ts", "export async function f() { const { a, b: c } = await aload(); }\n", "aload")
    assert (c["result"], c["result_members"], c["awaited"]) == (["attribute"], ["a", "b"], True)
