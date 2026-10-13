"""Turn a contract into an executable interface test."""

from __future__ import annotations

from ..core.models import Contract
from .static import module_names

_TEMPLATE = '''def test_contract_{name}():
    """Interface of {symbol}, contract version {version}."""
    import importlib
    import inspect

    target = importlib.import_module({module!r})
    for part in {parts!r}:
        assert hasattr(target, part), "{symbol} no longer exists"
        target = getattr(target, part)
    fields, expected = {fields!r}, {params!r}
    known = set(dir(target))
    for cls in getattr(target, "__mro__", ()):
        known |= set(getattr(cls, "__annotations__", ()))
    if fields and hasattr(target, "__init__"):  # attributes that only exist on instances
        known |= set(getattr(target.__init__, "__code__", None) and target.__init__.__code__.co_names or ())
    assert not [f for f in fields if f not in known], "fields were removed"
    if expected is None:
        return
    assert inspect.iscoroutinefunction(target) == {is_async!r}, "sync/async changed"
    kinds = {{"POSITIONAL_ONLY": "positional", "POSITIONAL_OR_KEYWORD": "positional", "KEYWORD_ONLY": "keyword",
             "VAR_POSITIONAL": "vararg", "VAR_KEYWORD": "kwarg"}}
    actual = [(p.name, kinds[p.kind.name], p.default is p.empty and p.kind.name[:3] != "VAR")
              for p in inspect.signature(target).parameters.values() if p.name not in ("self", "cls")]
    missing = [p for p in expected if (p[0], p[1]) not in [(a[0], a[1]) for a in actual]]
    assert not missing, "parameters removed, renamed or changed in kind: %r" % (missing,)
    order = [a[0] for a in actual if a[1] == "positional"]
    before = [p[0] for p in expected if p[1] == "positional"]
    assert order[:len(before)] == before, "positional parameters were reordered"
    was_required = {{p[0]: p[2] for p in expected}}
    stricter = [a[0] for a in actual if a[2] and not was_required.get(a[0], False)]
    assert not stricter, "parameters are newly required: %r" % (stricter,)
'''


def contract_check(contract: Contract, roots: list[str] | None = None) -> str:
    """Pytest source asserting that callers written against ``contract`` still bind.

    Covers existence, parameter names, kinds, order and requiredness, async-ness and field names. It does
    not compare type annotations or behaviour. Raises ValueError for anything that is not a Python symbol.
    """
    path, _, qualname = contract.symbol_id.partition("::")
    modules = module_names(path, roots or [])
    if set(path) & set('"\\\n') or not modules or not qualname or not all(p.isidentifier() for p in qualname.split(".")):
        raise ValueError(f"not an importable Python symbol: {contract.symbol_id}")
    params = None
    if contract.signature:
        params = [(p.name, p.kind, p.required) for p in contract.signature.params if p.name not in ("self", "cls")]
    return _TEMPLATE.format(
        name=qualname.replace(".", "_"), symbol=contract.symbol_id, version=int(contract.version), module=modules[0],
        parts=qualname.split("."), fields=sorted(contract.fields), params=params,
        is_async=bool(contract.signature and contract.signature.is_async),
    )  # fmt: skip
