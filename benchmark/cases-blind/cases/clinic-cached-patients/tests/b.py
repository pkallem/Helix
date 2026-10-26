import pytest

from clinicq.access import Refused
from clinicq.desk import Desk
from clinicq.tidy import tidy_phones


def test_tidy(conn, desk):
    ines = desk.add_patient("Ines", " +44 (20) 555-0101")
    omar = desk.add_patient("Omar", "0205550102")
    desk.add_patient("Eve")
    with pytest.raises(Refused):
        tidy_phones(Desk(conn, "doctor"))
    assert tidy_phones(desk) == 1
    assert desk.patient(ines)["phone"] == "+44205550101"
    assert desk.patient(omar)["phone"] == "0205550102"
    assert tidy_phones(desk) == 0
