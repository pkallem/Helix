from clinicq.db import connect, migrate
from clinicq.desk import Desk


def test_email(desk):
    pid = desk.add_patient("Ines", "020 555 0101", "ines@example.com")
    assert desk.patient(pid)["email"] == "ines@example.com"
    assert desk.patient(desk.add_patient("Omar"))["email"] is None


def test_upgrade(conn):
    conn.execute("ALTER TABLE patients DROP COLUMN email")
    conn.execute("INSERT INTO patients (name) VALUES ('Ines')")
    conn.execute("PRAGMA user_version = 2")
    conn.execute("DROP TABLE IF EXISTS waiting")
    migrate(conn)
    assert Desk(conn, "doctor").patient(1)["email"] is None
