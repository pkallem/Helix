from gridbots import Bus, Robot
from gridbots.point import Point


def test_position_has_names():
    robot = Robot("r1", Bus(), pos=(4, 1))
    assert (robot.pos.x, robot.pos.y) == (4, 1)
    robot.move("N")
    assert robot.pos == Point(4, 2)
