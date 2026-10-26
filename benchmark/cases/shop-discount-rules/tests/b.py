from shopkit.pricing import bulk_discount, line_total


def test_steps():
    assert [bulk_discount(q) for q in (9, 10, 24, 25, 49, 50)] == [0, 0.10, 0.10, 0.20, 0.20, 0.25]
    assert line_total(1.00, 25) == 20.00
