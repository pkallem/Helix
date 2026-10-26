from datetime import date
from decimal import Decimal

import pytest

from ledgerline.book import Book


def test_entries_cannot_be_changed():
    entry = Book().post(date(2026, 1, 10), {"cash": "5", "sales": "-5"})
    with pytest.raises(AttributeError):
        entry.on = date(2026, 1, 11)
    with pytest.raises(AttributeError):
        entry.lines[0].amount = Decimal(7)
    with pytest.raises(TypeError):
        entry.lines[0] = entry.lines[1]
