from datetime import date, datetime

import pytest


def test_move(desk):
    pid = desk.add_patient("Ines")
    aid = desk.book(pid, datetime(2025, 5, 6, 9, 0), minutes=45)
    desk.move(aid, datetime(2025, 5, 8, 11, 0))
    assert desk.day(date(2025, 5, 6)) == []
    (moved,) = desk.day(date(2025, 5, 8))
    assert (moved["id"], moved["minutes"], moved["starts_at"].hour) == (aid, 45, 11)
    with pytest.raises(LookupError):
        desk.move(aid + 1, datetime(2025, 5, 8, 11, 0))
