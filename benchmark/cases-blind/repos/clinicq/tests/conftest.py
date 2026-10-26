import pytest

from clinicq.db import connect
from clinicq.desk import Desk


@pytest.fixture
def conn():
    conn = connect()
    yield conn
    conn.close()


@pytest.fixture
def desk(conn):
    return Desk(conn, "reception")
