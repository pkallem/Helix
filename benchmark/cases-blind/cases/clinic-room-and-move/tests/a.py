from datetime import date, datetime


def test_room(desk):
    pid = desk.add_patient("Ines")
    desk.book(pid, datetime(2025, 5, 6, 9, 0), room="B2")
    desk.book(pid, datetime(2025, 5, 6, 10, 0))
    assert [a["room"] for a in desk.day(date(2025, 5, 6))] == ["B2", None]
