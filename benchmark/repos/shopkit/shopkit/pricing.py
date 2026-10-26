"""Prices and discounts."""


def bulk_discount(quantity: int) -> float:
    """Fraction taken off a line for buying many of the same product."""
    if quantity >= 50:
        return 0.25
    if quantity >= 10:
        return 0.10
    return 0.0


def line_total(unit_price: float, quantity: int) -> float:
    gross = unit_price * quantity
    return round(gross * (1 - bulk_discount(quantity)), 2)


def order_total(conn, order_id: int) -> float:
    """What the customer pays for the order."""
    rows = conn.execute(
        "SELECT unit_price, quantity FROM order_lines WHERE order_id = ?", (order_id,)
    ).fetchall()
    return round(sum(line_total(r["unit_price"], r["quantity"]) for r in rows), 2)
