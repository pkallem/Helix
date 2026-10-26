from datetime import datetime, timedelta

import pytest

from clinicq.access import Refused
from clinicq.desk import Desk


def test_nurse(conn, desk):
    pid = desk.add_patient("Ines")
    nurse = Desk(conn, "nurse")
    start = datetime.now().replace(microsecond=0) + timedelta(days=3)
    aid = nurse.book(pid, start)
    assert nurse.patient(pid)["name"] == "Ines"
    nurse.cancel(aid)
    assert nurse.day(start.date()) == []
    with pytest.raises(Refused):
        nurse.update_phone(pid, "1")
