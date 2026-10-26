from quillc import calc


def test_products_and_calls():
    assert calc("2max(1, 3)") == 6
    assert calc("max(1, 2)(x + 1)", x=5) == 12
    assert calc("2x + 3abs(-2)", x=5) == 16
