from kiln import Runner, needs


class Recipe:
    def do_a(self, config):
        pass

    @needs("a")
    def do_b(self, config):
        pass


def test_planned_tasks_are_timed():
    runner = Runner(Recipe(), {})
    steps = runner.plan("b")
    assert runner.timings == {}
    runner.run("b")
    assert list(runner.timings) == steps == ["a", "b"]
