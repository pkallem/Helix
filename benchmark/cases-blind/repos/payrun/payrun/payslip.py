from __future__ import annotations

from .model import Pay


def line(label: str, amount) -> str:
    return f"{label:<24}{amount:>10}"


def render(pay: Pay) -> str:
    lines = [pay.employee.name, line("Gross", pay.gross)]
    for name, amount in pay.taken.items():
        lines.append(line(name.replace("_", " ").capitalize(), -amount))
    lines.append(line("Net", pay.net))
    return "\n".join(lines)
