from gridbots import Bus, Robot
from gridbots.home import route_home


def test_route_home():
    robot = Robot("r1", Bus())
    assert route_home(robot) == ""
    robot.run("NEE")
    assert route_home(robot) == "WWS"
    robot.run("WWWSS")
    assert route_home(robot) == "EN"
