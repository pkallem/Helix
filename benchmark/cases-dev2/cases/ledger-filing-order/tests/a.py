from datetime import date

import pytest

from ledgerline.book import Book, PeriodClosed


def test_filing_goes_forward():
    book = Book()
    book.close_through(date(2026, 2, 28))
    book.close_through(date(2026, 2, 28))
    with pytest.raises(PeriodClosed):
        book.close_through(date(2026, 1, 31))
    assert book.closed_through == date(2026, 2, 28)
