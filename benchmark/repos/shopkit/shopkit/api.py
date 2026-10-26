"""JSON handlers. Each returns (status code, body)."""

from .customers import find_customer
from .errors import ShopError
from .orders import place_order
from .pricing import order_total


def get_customer(conn, email: str):
    customer = find_customer(conn, email)
    if customer is None:
        return 404, {"error": "customer not found"}
    return 200, {"id": customer.id, "email": customer.email, "name": customer.name}


def post_order(conn, body: dict):
    customer = find_customer(conn, body.get("email", ""))
    if customer is None:
        return 404, {"error": "customer not found"}
    try:
        order_id = place_order(conn, customer, body.get("items", {}))
    except ShopError as exc:
        return 400, {"error": f"{type(exc).__name__}: {exc}"}
    return 201, {"order_id": order_id, "total": f"{order_total(conn, order_id):.2f}"}
