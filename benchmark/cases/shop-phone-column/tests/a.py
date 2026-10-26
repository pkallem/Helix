from shopkit.customers import add_customer, find_customer, set_phone


def test_phone(conn, ada):
    assert ada.phone == ""
    bob = add_customer(conn, "bob@example.com", "Bob", phone="555-1")
    assert find_customer(conn, "bob@example.com") == bob
    set_phone(conn, ada, "555-2")
    assert find_customer(conn, "ada@example.com").phone == "555-2"
