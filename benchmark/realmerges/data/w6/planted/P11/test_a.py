import pytest

from jinja2 import ChoiceLoader
from jinja2 import DictLoader
from jinja2 import Environment
from jinja2 import FunctionLoader


def test_loader_without_support_is_skipped():
    loader = ChoiceLoader(
        [
            FunctionLoader({"generated.html": "x"}.get),
            DictLoader({"b.html": "b", "a.html": "a"}),
        ]
    )
    assert loader.list_templates() == ["a.html", "b.html"]
    env = Environment(loader=loader)
    assert env.list_templates(filter_func=lambda n: n < "b") == ["a.html"]


def test_single_loader_still_raises():
    with pytest.raises(TypeError):
        Environment(loader=FunctionLoader(lambda name: None)).list_templates()
