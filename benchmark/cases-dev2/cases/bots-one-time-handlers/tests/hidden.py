from gridbots import Bus, Robot
from gridbots.fence import Fence


def test_fence_behind_a_one_time_handler():
    bus = Bus()
    started = []
    bus.once("moved", lambda robot, **_: started.append(robot.name))
    fence = Fence(bus, 1, 1)
    assert Robot("r1", bus).run("EEE") == 1
    assert started == fence.escaped == ["r1"]
