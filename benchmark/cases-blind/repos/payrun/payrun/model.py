from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class Employee:
    name: str
    rate: Decimal  # per hour


@dataclass
class Pay:
    employee: Employee
    hours: Decimal
    gross: Decimal
    taken: dict[str, Decimal] = field(default_factory=dict)  # deduction name -> amount

    @property
    def net(self) -> Decimal:
        return self.gross - sum(self.taken.values())
