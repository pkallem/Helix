"""Customer accounts."""

from dataclasses import dataclass


@dataclass
class Customer:
    id: int
    email: str
    name: str


def normalize_email(email: str) -> str:
    return email.strip().lower()


def add_customer(conn, email: str, name: str) -> Customer:
    cur = conn.execute(
        "INSERT INTO customers (email, name) VALUES (?, ?)", (normalize_email(email), name)
    )
    return Customer(cur.lastrowid, normalize_email(email), name)


def find_customer(conn, email: str):
    """Look a customer up by email. Returns None when there is no such customer."""
    row = conn.execute(
        "SELECT id, email, name FROM customers WHERE email = ?", (normalize_email(email),)
    ).fetchone()
    if row is None:
        return None
    return Customer(row["id"], row["email"], row["name"])


def close_account(conn, customer: Customer) -> None:
    conn.execute("UPDATE customers SET closed = 1 WHERE id = ?", (customer.id,))
