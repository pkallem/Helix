from clinicq.desk import Desk


def test_second_lookup_does_not_query(conn, desk):
    pid = desk.add_patient("Ines", "1")
    statements = []
    desk.patient(pid)
    conn.set_trace_callback(statements.append)
    desk.patient(pid)["name"] = "changed by the caller"
    assert desk.patient(pid)["name"] == "Ines"
    assert statements == []


def test_change_is_seen(desk):
    pid = desk.add_patient("Ines", "1")
    assert desk.patient(pid)["phone"] == "1"
    desk.update_phone(pid, "2")
    assert desk.patient(pid)["phone"] == "2"
