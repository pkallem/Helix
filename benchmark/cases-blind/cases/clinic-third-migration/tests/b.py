from clinicq.waiting import call_next, join


def test_waiting_list(conn, desk):
    ines, omar = desk.add_patient("Ines"), desk.add_patient("Omar")
    assert call_next(conn) is None
    join(conn, omar)
    join(conn, ines)
    join(conn, omar)
    assert [call_next(conn), call_next(conn), call_next(conn)] == [omar, ines, None]
