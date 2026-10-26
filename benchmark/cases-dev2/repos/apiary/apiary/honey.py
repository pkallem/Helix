def record_harvest(db, hive, year, kilos):
    db.execute("INSERT INTO harvests VALUES (?, ?, ?)", [hive, year, kilos])


def total(db, year):
    row = db.execute("SELECT kilos FROM yearly WHERE year = ?", [year]).fetchone()
    return row[0] if row else 0
