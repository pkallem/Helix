import pytest

from shopkit import catalog, customers, db


@pytest.fixture
def conn():
    conn = db.connect()
    catalog.add_product(conn, "PEN", "Pen", 2.50, stock=100)
    catalog.add_product(conn, "MUG", "Mug", 12.00, stock=60)
    catalog.add_product(conn, "LAMP", "Lamp", 80.00, stock=5)
    yield conn
    conn.close()


@pytest.fixture
def ada(conn):
    return customers.add_customer(conn, "ada@example.com", "Ada Lovelace")
