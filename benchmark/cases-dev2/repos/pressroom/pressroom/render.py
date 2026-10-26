import re
from pathlib import Path

from .filters import apply

TEMPLATES = Path(__file__).parent / "templates"
SLOT = re.compile(r"\{\{\s*(\w+)((?:\|\w+)*)\s*\}\}")


def fill(template: str, context: dict) -> str:
    def value(match):
        out = context[match[1]]
        for name in match[2].split("|")[1:]:
            out = apply(name, out)
        return str(out)
    return SLOT.sub(value, template)


def render(name: str, context: dict) -> str:
    return fill((TEMPLATES / f"{name}.html").read_text().strip(), context)
