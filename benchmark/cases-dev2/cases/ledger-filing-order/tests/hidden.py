from datetime import date

import pytest

from ledgerline.book import Book, PeriodClosed


def test_reversing_an_entry_after_filing():
    book = Book()
    book.post(date(2026, 1, 10), {"cash": "5", "sales": "-5"})
    book.close_through(date(2026, 1, 31))
    assert book.reverse(1, on=date(2026, 2, 3)).on == date(2026, 1, 10)
    with pytest.raises(PeriodClosed):
        book.close_through(date(2026, 1, 1))
    assert book.balance("cash") == 0
