import importlib
from collections import deque


def resolve(ref):
    """The function behind a reference such as "package.module:function"."""
    module, _, name = ref.partition(":")
    return getattr(importlib.import_module(module), name)


class Worker:
    def __init__(self, ctx, clock=None):
        self.ctx = ctx
        self.clock = clock or (lambda: 0)
        self.queue = deque()
        self.failed = []

    def put(self, task, **args):
        self.queue.append({"task": task, "args": args})

    def run_once(self):
        """Run the next job. False if there was none."""
        if not self.queue:
            return False
        job = self.queue.popleft()

        handler = resolve(job["task"])
        args = job["args"]

        try:
            handler(self.ctx, **args)
        except Exception as error:
            self.failed.append((job["task"], str(error)))
        return True

    def run_all(self):
        while self.run_once():
            pass
