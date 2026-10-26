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


def test_missing_dependency_is_not_a_missing_target(modules):
    with pytest.raises(ModuleNotFoundError) as info:
        wrapt.resolve_path("w6_needs", "function")
    assert info.value.name == "w6_not_installed"
    assert not isinstance(info.value, wrapt.TargetModuleNotFoundError)


def test_missing_target(modules):
    for name in ["w6_missing", "w6_missing.sub", "w6_plain.sub"]:
        with pytest.raises(wrapt.TargetModuleNotFoundError):
            wrapt.resolve_path(name, "function")
