"""A double-entry book. Amounts are Decimals: positive is a debit, negative a credit."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


class LedgerError(Exception):
    pass


@dataclass
class Line:
    account: str
    amount: Decimal


@dataclass
class Entry:
    number: int
    on: date
    lines: list[Line] = field(default_factory=list)
    memo: str = ""


class Book:
    def __init__(self) -> None:
        self.entries: list[Entry] = []
        self.closed_through: date | None = None

    def close_through(self, day: date) -> None:
        """Record that the accounts up to and including this day have been filed."""
        self.closed_through = day

    def post(self, on: date, amounts: dict[str, str], memo: str = "") -> Entry:
        lines = [Line(account, Decimal(amount)) for account, amount in amounts.items()]
        if sum(line.amount for line in lines) != 0:
            raise LedgerError("entry does not balance")

        entry = Entry(len(self.entries) + 1, on, lines, memo)
        self.entries.append(entry)
        return entry

    def entry(self, number: int) -> Entry:
        if not 1 <= number <= len(self.entries):
            raise LedgerError(f"no entry {number}")
        return self.entries[number - 1]

    def reverse(self, number: int, on: date) -> Entry:
        """Cancel an entry by posting its opposite."""
        original = self.entry(number)
        opposite = {line.account: str(-line.amount) for line in original.lines}
        return self.post(on, opposite, f"reversal of {number}")

    def balance(self, account: str) -> Decimal:
        return sum((line.amount for e in self.entries for line in e.lines if line.account == account), Decimal(0))
