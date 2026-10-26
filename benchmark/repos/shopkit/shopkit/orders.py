"""Placing and tracking orders."""

import time

from . import catalog
from .customers import Customer
from .errors import InvalidOrder


def place_order(conn, customer: Customer, items: dict, now: float | None = None) -> int:
    """Create an order from a mapping of sku to quantity. Returns the order id."""
    if not items:
        raise InvalidOrder("an order needs at least one item")
    for sku, quantity in items.items():
        if quantity < 1:
            raise InvalidOrder(f"bad quantity for {sku}")
        catalog.take_stock(conn, sku, quantity)
    created = time.time() if now is None else now
    cur = conn.execute(
        "INSERT INTO orders (customer_id, created_at) VALUES (?, ?)", (customer.id, created)
    )
    for sku, quantity in items.items():
        conn.execute(
            "INSERT INTO order_lines VALUES (?, ?, ?, ?)",
            (cur.lastrowid, sku, quantity, catalog.price_of(conn, sku)),
        )
    return cur.lastrowid


def order_status(conn, order_id: int) -> str:
    row = conn.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise KeyError(order_id)
    return row["status"]


def set_status(conn, order_id: int, status: str) -> None:
    if status not in ("open", "shipped", "delivered", "closed"):
        raise InvalidOrder(f"unknown status {status}")
    conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
