from datetime import date

import pytest

from ledgerline.book import Book, PeriodClosed


def test_filed_period_is_protected():
    book = Book()
    book.close_through(date(2026, 1, 31))
    with pytest.raises(PeriodClosed):
        book.post(date(2026, 1, 31), {"cash": "5", "sales": "-5"})
    assert book.post(date(2026, 2, 1), {"cash": "5", "sales": "-5"}).number == 1
