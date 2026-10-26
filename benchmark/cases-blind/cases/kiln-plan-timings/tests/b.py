import time

from kiln import Runner, needs


class Recipe:
    def do_slow(self, config):
        config["now"] += 5

    @needs("slow")
    def do_all(self, config):
        config["now"] += 1


def test_timings(monkeypatch):
    clock = {"now": 100}
    monkeypatch.setattr(time, "perf_counter", lambda: clock["now"])
    runner = Runner(Recipe(), clock)
    runner.run("all")
    runner.run("slow")
    assert runner.timings == {"slow": 5, "all": 1}
