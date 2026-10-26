from datetime import date

from ledgerline.book import Book


def test_annotating_a_slim_entry():
    book = Book()
    entry = book.post(date(2026, 1, 10), {"cash": "5", "sales": "-5"}, "stall")
    book.annotate(1, "paid late")
    assert entry.memo == "stall; paid late" and not hasattr(entry, "__dict__")
