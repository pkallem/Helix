class UnknownTask(Exception):
    pass


class Runner:
    def __init__(self, recipe, config):
        self.recipe = recipe
        self.config = config
        self.done = []

    def run(self, task):
        """Run a task after the tasks it needs. Each task runs once."""
        if task in self.done:
            return
        for other in getattr(self._method(task), "needs", ()):
            self.run(other)
        self._execute(task)

    def _method(self, task):
        method = getattr(self.recipe, "do_" + task.replace("-", "_"), None)
        if method is None:
            raise UnknownTask(task)
        return method

    def _execute(self, task):
        method = self._method(task)
        method(self.config)
        self.done.append(task)
