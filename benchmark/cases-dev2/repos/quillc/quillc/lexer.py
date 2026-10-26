import re

TOKEN = re.compile(r"\s*(?:(?P<num>\d+(?:\.\d+)?)|(?P<name>[A-Za-z_]\w*)|(?P<op>\S))")


def tokenize(text):
    """List of (kind, text), closed by ("end", "")."""
    tokens = [(m.lastgroup, m[m.lastgroup]) for m in TOKEN.finditer(text)]
    return tokens + [("end", "")]
