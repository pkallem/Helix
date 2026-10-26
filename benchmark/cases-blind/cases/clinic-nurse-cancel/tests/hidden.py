from datetime import datetime

import pytest

from clinicq.desk import Desk


def test_nurse_and_past_appointment(conn, desk):
    nurse = Desk(conn, "nurse")
    aid = nurse.book(desk.add_patient("Ines"), datetime(2025, 5, 6, 9, 0))
    with pytest.raises(ValueError):
        nurse.cancel(aid, now=datetime(2025, 5, 6, 10, 0))
    nurse.cancel(aid, now=datetime(2025, 5, 6, 8, 0))
