import pytest

from kiln import Runner, UnknownTask, needs
from kiln.runner import CircularNeeds


class Recipe:
    def __init__(self):
        self.log = []

    def do_a(self, config):
        self.log.append("a")

    @needs("a")
    def do_b(self, config):
        self.log.append("b")

    @needs("a", "b", "gone")
    def do_c(self, config):
        pass

    @needs("y")
    def do_x(self, config):
        pass

    @needs("x")
    def do_y(self, config):
        pass


def test_plan():
    runner = Runner(Recipe(), {})
    assert runner.plan("b") == ["a", "b"]
    assert runner.recipe.log == []
    runner.run("a")
    assert runner.plan("b") == ["b"]


def test_problems_are_found_first():
    runner = Runner(Recipe(), {})
    with pytest.raises(UnknownTask):
        runner.run("c")
    assert runner.recipe.log == []
    with pytest.raises(CircularNeeds):
        runner.run("x")
