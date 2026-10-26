from gridbots import Bus, Robot


def test_once():
    bus = Bus()
    seen = []
    bus.once("moved", lambda heading, **_: seen.append("first " + heading))
    bus.on("moved", lambda heading, **_: seen.append(heading))
    Robot("r1", bus).run("NE")
    assert seen == ["first N", "N", "E"]
