"""Recursive descent parser. Nodes are tuples whose first item is the kind:
("num", 2.0), ("name", "x"), ("neg", node), ("bin", "+", left, right)."""

from .lexer import tokenize


class ParseError(ValueError):
    pass


class Parser:
    def __init__(self, text):
        self.tokens = tokenize(text)
        self.i = 0

    @property
    def token(self):
        return self.tokens[self.i]

    def advance(self):
        token = self.token
        self.i += 1
        return token

    def at(self, *ops):
        kind, text = self.token
        return kind == "op" and text in ops

    def expect(self, op):
        if not self.at(op):
            raise ParseError(f"expected {op!r}, got {self.token[1]!r}")
        self.advance()

    # grammar, loosest binding first

    def sum(self):
        node = self.product()
        while self.at("+", "-"):
            op = self.advance()[1]
            node = ("bin", op, node, self.product())
        return node

    def product(self):
        node = self.unary()
        while self.at("*", "/"):
            op = self.advance()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.at("-"):
            self.advance()
            return ("neg", self.unary())
        return self.atom()

    def atom(self):
        if self.at("("):
            self.advance()
            node = self.sum()
            self.expect(")")
            return node
        kind, text = self.advance()
        if kind == "num":
            return ("num", float(text))
        if kind == "name":
            return ("name", text)
        raise ParseError(f"unexpected {text or 'end of input'!r}")


def parse(text):
    parser = Parser(text)
    node = parser.sum()
    if parser.token[0] != "end":
        raise ParseError(f"unexpected {parser.token[1]!r}")
    return node
