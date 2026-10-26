from datetime import date
from decimal import Decimal

import pytest

from ledgerline.book import Book, LedgerError
from ledgerline.statements import filing_status, journal, month_movement

JAN = date(2026, 1, 10)


def test_posting():
    book = Book()
    book.post(JAN, {"cash": "20.50", "sales": "-20.50"}, "stall")
    assert book.balance("cash") == Decimal("20.50")
    assert month_movement(book, "sales", 2026, 1) == Decimal("-20.50")
    assert journal(book) == ["1 2026-01-10 stall"]
    with pytest.raises(LedgerError):
        book.post(JAN, {"cash": "1"})


def test_reversal_clears_the_balance():
    book = Book()
    book.post(JAN, {"cash": "5", "sales": "-5"})
    book.reverse(1, on=date(2026, 2, 3))
    assert book.balance("cash") == 0


def test_filing():
    book = Book()
    assert filing_status(book) == "nothing filed"
    book.close_through(date(2026, 1, 31))
    assert filing_status(book) == "filed through 2026-01-31"
