from datetime import date, datetime


def test_moved_appointment_keeps_its_room(desk):
    pid = desk.add_patient("Ines")
    aid = desk.book(pid, datetime(2025, 5, 6, 9, 0), minutes=45, room="B2")
    desk.move(aid, datetime(2025, 5, 8, 11, 0))
    (moved,) = desk.day(date(2025, 5, 8))
    assert (moved["room"], moved["minutes"]) == ("B2", 45)
