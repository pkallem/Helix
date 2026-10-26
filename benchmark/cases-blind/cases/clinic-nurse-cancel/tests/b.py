from datetime import date, datetime

import pytest


def test_past_appointments_stay(desk):
    aid = desk.book(desk.add_patient("Ines"), datetime(2025, 5, 6, 9, 0))
    with pytest.raises(ValueError):
        desk.cancel(aid)
    with pytest.raises(ValueError):
        desk.cancel(aid, now=datetime(2025, 5, 6, 9, 0))
    assert len(desk.day(date(2025, 5, 6))) == 1
    desk.cancel(aid, now=datetime(2025, 5, 6, 8, 59))
    assert desk.day(date(2025, 5, 6)) == []
    desk.cancel(aid)
