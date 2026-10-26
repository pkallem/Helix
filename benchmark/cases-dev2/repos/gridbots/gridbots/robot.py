HEADINGS = {"N": (0, 1), "E": (1, 0), "S": (0, -1), "W": (-1, 0)}


class Robot:
    def __init__(self, name, bus, pos=(0, 0)):
        self.name = name
        self.bus = bus
        self.pos = pos
        self.halted = False

    def move(self, heading):
        dx, dy = HEADINGS[heading]
        self.pos = (self.pos[0] + dx, self.pos[1] + dy)
        self.bus.emit("moved", robot=self, heading=heading)

    def halt(self):
        self.halted = True

    def run(self, route):
        """Follow a route such as "NNE". Returns the number of steps taken."""
        steps = 0
        for heading in route:
            if self.halted:
                break
            self.move(heading)
            steps += 1
        return steps
