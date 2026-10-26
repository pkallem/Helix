from gridbots import Bus, Robot
from gridbots.fence import Fence
from gridbots.odometer import Odometer


def test_fence_and_odometer():
    bus = Bus()
    meter, fence = Odometer(bus), Fence(bus, 2, 2)
    robot = Robot("r1", bus)
    assert robot.run("NNNN") == 2
    assert meter.steps["r1"] == 2 and fence.escaped == ["r1"]
