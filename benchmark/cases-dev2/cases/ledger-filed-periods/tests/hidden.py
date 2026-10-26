from datetime import date

from ledgerline.book import Book


def test_reversing_an_entry_after_filing():
    book = Book()
    book.post(date(2026, 1, 10), {"cash": "5", "sales": "-5"})
    book.close_through(date(2026, 1, 31))
    book.reverse(1, on=date(2026, 2, 3))
    assert book.balance("cash") == 0
