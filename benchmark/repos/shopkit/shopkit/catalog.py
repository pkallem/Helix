"""Products and stock."""

from .errors import OutOfStock


def add_product(conn, sku: str, title: str, price: float, stock: int = 0) -> None:
    conn.execute("INSERT INTO products VALUES (?, ?, ?, ?)", (sku, title, price, stock))


def price_of(conn, sku: str) -> float:
    row = conn.execute("SELECT price FROM products WHERE sku = ?", (sku,)).fetchone()
    if row is None:
        raise KeyError(sku)
    return row["price"]


def take_stock(conn, sku: str, quantity: int) -> None:
    cur = conn.execute(
        "UPDATE products SET stock = stock - ? WHERE sku = ? AND stock >= ?", (quantity, sku, quantity)
    )
    if cur.rowcount == 0:
        raise OutOfStock(sku)
