from gridbots import Bus, Robot
from gridbots.odometer import Odometer


def test_route():
    robot = Robot("r1", Bus())
    assert robot.run("NNE") == 3
    assert robot.pos == (1, 2)


def test_halted_robot_stays():
    robot = Robot("r1", Bus())
    robot.halt()
    assert robot.run("NN") == 0
