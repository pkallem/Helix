"""Functions on the hives. All take the database first."""


def add_hive(db, name, yard, queen=None, split_from=None, colour="white"):
    cursor = db.execute(
        "INSERT INTO hives (name, yard, queen, split_from, colour) VALUES (?, ?, ?, ?, ?)",
        [name, yard, queen, split_from, colour],
    )
    return cursor.lastrowid


def colour_of(db, hive):
    return db.execute("SELECT colour FROM hives WHERE id = ?", [hive]).fetchone()[0]


def queen_of(db, hive):
    return db.execute("SELECT queen FROM hives WHERE id = ?", [hive]).fetchone()[0]


def mark_dead(db, hive):
    db.execute("UPDATE hives SET dead = 1 WHERE id = ?", [hive])


def living(db, yard):
    return [name for name, in db.execute("SELECT name FROM living WHERE yard = ? ORDER BY name", [yard])]
