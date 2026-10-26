from gridbots import Bus, Robot
from gridbots.home import route_home


def test_robot_gets_home():
    robot = Robot("r1", Bus(), pos=(3, -2))
    robot.run(route_home(robot))
    assert (robot.pos.x, robot.pos.y) == (0, 0)
