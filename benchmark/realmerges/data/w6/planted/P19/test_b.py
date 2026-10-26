import sys

import pytest

import wrapt


@pytest.fixture
def modules(tmp_path, monkeypatch):
    (tmp_path / "w6_plain.py").write_text("def function():\n    return 1\n")
    (tmp_path / "w6_needs.py").write_text(
        "import w6_not_installed\n\ndef function():\n    return 1\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    yield
    sys.modules.pop("w6_plain", None)


def _double(wrapped, instance, args, kwargs):
    return wrapped(*args, **kwargs) * 2


def test_missing_ok(modules):
    for name in ["w6_missing", "w6_needs"]:
        result = wrapt.wrap_function_wrapper(name, "function", _double, missing_ok=True)
        assert result is None
        with pytest.raises(ModuleNotFoundError):
            wrapt.wrap_function_wrapper(name, "function", _double)


def test_present_module_is_wrapped(modules):
    wrapt.wrap_function_wrapper("w6_plain", "function", _double, missing_ok=True)
    import w6_plain

    assert w6_plain.function() == 2
