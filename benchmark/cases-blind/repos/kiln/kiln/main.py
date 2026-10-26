from .config import load
from .runner import Runner


def build(recipe, path, task):
    """Load the settings at ``path``, run one task and return the names of the tasks that ran."""
    config = load(path)
    runner = Runner(recipe, config)
    runner.run(task)
    return runner.done
