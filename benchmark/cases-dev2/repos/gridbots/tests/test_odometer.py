from gridbots import Bus, Robot
from gridbots.odometer import Odometer


def test_counts_per_robot():
    bus = Bus()
    meter = Odometer(bus)
    Robot("a", bus).run("NES")
    Robot("b", bus).run("W")
    assert meter.steps == {"a": 3, "b": 1}
