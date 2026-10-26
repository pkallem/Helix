from .evaluator import evaluate
from .parser import ParseError, parse


def calc(text, **names):
    return evaluate(parse(text), names)
