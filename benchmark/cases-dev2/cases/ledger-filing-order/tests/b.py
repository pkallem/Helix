from datetime import date

from ledgerline.book import Book
from ledgerline.statements import journal, month_movement


def test_month_is_put_right():
    book = Book()
    book.post(date(2026, 1, 10), {"cash": "5", "sales": "-5"})
    book.reverse(1, on=date(2026, 2, 3))
    assert month_movement(book, "cash", 2026, 1) == month_movement(book, "cash", 2026, 2) == 0
    assert journal(book)[1] == "2 2026-01-10 reversal of 1, made 2026-02-03"
