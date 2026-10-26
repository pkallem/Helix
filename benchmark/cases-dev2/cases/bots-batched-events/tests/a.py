from gridbots import Bus, Robot


def test_handlers_run_after_the_route():
    bus = Bus()
    seen = []
    bus.on("moved", lambda robot, heading: seen.append((heading, robot.pos)))
    robot = Robot("r1", bus)
    robot.run("NE")
    assert seen == [("N", (1, 1)), ("E", (1, 1))]
    robot.move("E")
    assert seen[-1] == ("E", (2, 1))
