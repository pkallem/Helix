from clinicq.tidy import tidy_phones


def test_tidy_after_lookup(desk):
    pid = desk.add_patient("Ines", "020 555")
    assert desk.patient(pid)["phone"] == "020 555"
    assert tidy_phones(desk) == 1
    assert desk.patient(pid)["phone"] == "020555"
