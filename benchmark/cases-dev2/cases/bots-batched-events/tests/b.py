from gridbots import Bus, Robot
from gridbots.fence import Fence


def test_robot_is_halted_at_the_edge():
    bus = Bus()
    fence = Fence(bus, 3, 2)
    robot = Robot("r1", bus)
    assert robot.run("EEEEEE") == 3
    assert robot.pos == (3, 0) and fence.escaped == ["r1"]


def test_robot_on_the_floor_goes_on():
    bus = Bus()
    fence = Fence(bus, 3, 2)
    assert Robot("r1", bus).run("EENWW") == 5 and fence.escaped == []
