"""Template filters. Every module in this package is loaded; `@register("name")` makes a filter available."""

import importlib
import pkgutil

REGISTRY = {}


def register(name):
    def wrap(fn):
        REGISTRY[name] = fn
        return fn
    return wrap


def load_all():
    for info in pkgutil.iter_modules(__path__):
        importlib.import_module(f"{__name__}.{info.name}")


def apply(name, value):
    load_all()
    return REGISTRY[name](value)
