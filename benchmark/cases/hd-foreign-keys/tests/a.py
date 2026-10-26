import sqlite3

import pytest


def test_foreign_keys(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO comments VALUES (99, 'a', 'b')")
