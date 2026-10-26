from jinja2 import ChoiceLoader
from jinja2 import DictLoader
from jinja2 import Environment
from jinja2 import FunctionLoader


def test_listed_template():
    # the template is not compiled, a syntax error does not matter
    env = Environment(loader=DictLoader({"a.html": "{% if %}"}))
    assert env.has_template("a.html")
    assert not env.has_template("b.html")


def test_loader_without_list():
    env = Environment(loader=FunctionLoader({"a.html": "a"}.get))
    assert env.has_template("a.html")
    assert not env.has_template("b.html")


def test_choice_with_loader_without_list():
    env = Environment(
        loader=ChoiceLoader(
            [
                DictLoader({"a.html": "a"}),
                FunctionLoader({"generated.html": "x"}.get),
            ]
        )
    )
    assert env.has_template("a.html")
    assert env.has_template("generated.html")
    assert not env.has_template("missing.html")
