from collections import Counter


class Odometer:
    """Counts the steps of every robot on a bus."""

    def __init__(self, bus):
        self.steps = Counter()
        bus.on("moved", self._moved)

    def _moved(self, robot, **_):
        self.steps[robot.name] += 1
