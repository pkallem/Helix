"""Read-only reports for the back office."""

from .pricing import order_total


def revenue(conn) -> float:
    """Total value of all orders."""
    ids = [r["id"] for r in conn.execute("SELECT id FROM orders")]
    return round(sum(order_total(conn, i) for i in ids), 2)


def low_stock(conn, threshold: int = 5) -> list:
    rows = conn.execute("SELECT sku FROM products WHERE stock <= ? ORDER BY sku", (threshold,))
    return [r["sku"] for r in rows]
