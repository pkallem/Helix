"""Giving money back."""

from dataclasses import dataclass

from .pricing import order_total


@dataclass
class Refund:
    id: int
    order_id: int
    amount: float
    status: str


def refund(conn, order_id: int) -> Refund:
    """Pay back the full value of an order."""
    amount = order_total(conn, order_id)
    cur = conn.execute(
        "INSERT INTO refunds (order_id, amount, status) VALUES (?, ?, 'paid')", (order_id, amount)
    )
    return Refund(cur.lastrowid, order_id, amount, "paid")


def refunded_amount(conn, order_id: int) -> float:
    """Money that has actually gone back to the customer for this order."""
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM refunds WHERE order_id = ? AND status = 'paid'",
        (order_id,),
    ).fetchone()
    return row["total"]
