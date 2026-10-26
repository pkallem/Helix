from datetime import date

from ledgerline.book import Book
from ledgerline.statements import journal


def test_annotate():
    book = Book()
    book.post(date(2026, 1, 10), {"cash": "5", "sales": "-5"}, "stall")
    book.post(date(2026, 1, 11), {"cash": "6", "sales": "-6"})
    book.annotate(1, "paid late")
    book.annotate(2, "rain")
    assert journal(book) == ["1 2026-01-10 stall; paid late", "2 2026-01-11 rain"]
