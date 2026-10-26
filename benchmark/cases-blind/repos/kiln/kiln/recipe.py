def needs(*tasks):
    """Decorator for a ``do_`` method: the tasks that have to run before it."""

    def mark(method):
        method.needs = tasks
        return method

    return mark
