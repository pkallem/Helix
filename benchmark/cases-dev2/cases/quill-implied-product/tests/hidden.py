from quillc import calc


def test_products_and_calls():
    assert calc("2max(1, 3)") == 6
    assert calc("x(1 + abs(-2))", x=5) == 15
