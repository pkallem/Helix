import pytest

from toolz import get_in


def test_type_errors_are_not_hidden():
    with pytest.raises(TypeError):
        get_in(["a", "b"], {"a": 1}, default=0)
    assert get_in(["a", 5], {"a": [1]}, default=0) == 0
    assert get_in(["b"], {"a": [1]}) is None
