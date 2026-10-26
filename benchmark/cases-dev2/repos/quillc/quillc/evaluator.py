import operator

OPERATORS = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}


class Evaluator:
    def __init__(self, names):
        self.names = names

    def visit(self, node):
        return getattr(self, "visit_" + node[0])(*node[1:])

    def visit_num(self, value):
        return value

    def visit_name(self, name):
        try:
            return self.names[name]
        except KeyError:
            raise NameError(f"unknown name {name}") from None

    def visit_neg(self, node):
        return -self.visit(node)

    def visit_bin(self, op, left, right):
        return OPERATORS[op](self.visit(left), self.visit(right))


def evaluate(node, names=None):
    return Evaluator(names or {}).visit(node)
