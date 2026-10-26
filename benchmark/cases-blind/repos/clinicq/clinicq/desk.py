from datetime import datetime

from .access import require


class Desk:
    """Everything a member of staff can do. Times are naive datetimes in the practice's own time."""

    def __init__(self, conn, role):
        self.conn = conn
        self.role = role

    # patients

    def add_patient(self, name, phone=None):
        require(self.role, "edit_patient")
        with self.conn:
            cur = self.conn.execute("INSERT INTO patients (name, phone) VALUES (?, ?)", (name, phone))
        return cur.lastrowid

    def patient(self, patient_id):
        require(self.role, "see_patient")
        row = self.conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if row is None:
            raise LookupError(f"no patient {patient_id}")
        return dict(row)

    def update_phone(self, patient_id, phone):
        require(self.role, "edit_patient")
        with self.conn:
            self.conn.execute("UPDATE patients SET phone = ? WHERE id = ?", (phone, patient_id))

    # appointments

    def book(self, patient_id, starts_at, minutes=15):
        require(self.role, "book")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO appointments (patient_id, starts_at, minutes) VALUES (?, ?, ?)",
                (patient_id, starts_at.isoformat(), minutes),
            )
        return cur.lastrowid

    def cancel(self, appointment_id):
        require(self.role, "cancel")
        with self.conn:
            self.conn.execute("DELETE FROM appointments WHERE id = ?", (appointment_id,))

    def day(self, date):
        """The appointments of one day, earliest first."""
        rows = self.conn.execute(
            "SELECT * FROM appointments WHERE date(starts_at) = ? ORDER BY starts_at", (date.isoformat(),)
        )
        return [{**dict(r), "starts_at": datetime.fromisoformat(r["starts_at"])} for r in rows]
