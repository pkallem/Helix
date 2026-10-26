from __future__ import annotations

from decimal import Decimal

from .book import Book


def month_movement(book: Book, account: str, year: int, month: int) -> Decimal:
    total = Decimal(0)
    for entry in book.entries:
        if (entry.on.year, entry.on.month) == (year, month):
            total += sum(line.amount for line in entry.lines if line.account == account)
    return total


def journal(book: Book) -> list[str]:
    return [f"{e.number} {e.on.isoformat()} {e.memo}".rstrip() for e in book.entries]


def filing_status(book: Book) -> str:
    return f"filed through {book.closed_through}" if book.closed_through else "nothing filed"
