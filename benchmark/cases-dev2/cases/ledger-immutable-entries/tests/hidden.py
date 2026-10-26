from datetime import date

import pytest

from ledgerline.book import Book


def test_annotated_entry_is_still_immutable():
    book = Book()
    book.post(date(2026, 1, 10), {"cash": "5", "sales": "-5"}, "stall")
    book.annotate(1, "paid late")
    assert book.entry(1).memo == "stall; paid late"
    with pytest.raises(AttributeError):
        book.entry(1).memo = "x"
