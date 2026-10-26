from datetime import date, datetime

import pytest

from clinicq.access import Refused
from clinicq.db import connect, version
from clinicq.desk import Desk


def test_patient(desk):
    pid = desk.add_patient("Ines", "020 555 0101")
    desk.update_phone(pid, "020 555 0199")
    assert desk.patient(pid)["phone"] == "020 555 0199"
    with pytest.raises(LookupError):
        desk.patient(pid + 1)


def test_day(desk):
    pid = desk.add_patient("Ines")
    late = desk.book(pid, datetime(2025, 5, 6, 15, 0))
    desk.book(pid, datetime(2025, 5, 6, 9, 30), minutes=30)
    desk.book(pid, datetime(2025, 5, 7, 9, 30))
    assert [a["starts_at"].hour for a in desk.day(date(2025, 5, 6))] == [9, 15]
    desk.cancel(late)
    assert len(desk.day(date(2025, 5, 6))) == 1


def test_roles(conn):
    with pytest.raises(Refused):
        Desk(conn, "doctor").add_patient("Ines")
    with pytest.raises(Refused):
        Desk(conn, "cleaner").patient(1)


def test_reopen(tmp_path):
    first = connect(tmp_path / "clinic.db")
    before = version(first)
    Desk(first, "reception").add_patient("Ines")
    first.close()
    again = connect(tmp_path / "clinic.db")
    assert version(again) == before
    assert Desk(again, "doctor").patient(1)["name"] == "Ines"
    again.close()
