from shopkit import api


def test_get_customer(conn, ada):
    assert api.get_customer(conn, "ada@example.com") == (
        200, {"id": ada.id, "email": "ada@example.com", "name": "Ada Lovelace"},
    )
    assert api.get_customer(conn, "nobody@example.com")[0] == 404


def test_post_order(conn, ada):
    status, body = api.post_order(conn, {"email": "ada@example.com", "items": {"MUG": 2}})
    assert (status, body["total"]) == (201, "24.00")
    assert api.post_order(conn, {"email": "nobody@example.com", "items": {"MUG": 2}})[0] == 404
    assert api.post_order(conn, {"email": "ada@example.com", "items": {"LAMP": 9}})[0] == 400
