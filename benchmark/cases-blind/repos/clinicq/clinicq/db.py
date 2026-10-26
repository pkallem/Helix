import sqlite3
from pathlib import Path

MIGRATIONS = Path(__file__).with_name("migrations")


def version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn):
    """Bring the database up to date. The number of the last script applied is kept in the database."""
    for script in sorted(MIGRATIONS.glob("*.sql")):
        number = int(script.name.split("_")[0])
        if number > version(conn):
            conn.executescript(script.read_text())
            conn.execute(f"PRAGMA user_version = {number}")


def connect(path=":memory:"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn
