from datetime import date

from ledgerline.book import Book


def test_no_instance_dictionaries():
    entry = Book().post(date(2026, 1, 10), {"cash": "5", "sales": "-5"})
    assert not hasattr(entry, "__dict__") and not hasattr(entry.lines[0], "__dict__")
