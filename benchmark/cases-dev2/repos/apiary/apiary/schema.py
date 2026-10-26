"""Creates and updates the database of a beekeeper."""
import re
import sqlite3
from pathlib import Path

SQL = Path(__file__).parent / "sql"


def steps():
    """The scripts sql/steps/NNNN-name.sql by number."""
    found = {}
    for path in sorted(SQL.glob("steps/*.sql")):
        found[int(re.match(r"\d+", path.name)[0])] = path
    return found


def update(db):
    db.execute("CREATE TABLE IF NOT EXISTS applied (step INTEGER PRIMARY KEY)")
    done = {step for step, in db.execute("SELECT step FROM applied")}
    for step, path in steps().items():
        if step not in done:
            db.executescript(path.read_text())
            db.execute("INSERT INTO applied VALUES (?)", [step])
    # derived tables are cheap, so they are simply made anew each time
    for path in sorted(SQL.glob("derived/*.sql")):
        db.executescript(path.read_text())
    db.commit()


def open_db(path=":memory:"):
    db = sqlite3.connect(path)
    update(db)
    return db
