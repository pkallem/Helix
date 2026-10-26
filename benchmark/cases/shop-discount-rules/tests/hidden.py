from shopkit.pricing import MAX_DISCOUNT, line_total


def test_steps_survive_the_cap():
    assert MAX_DISCOUNT == 0.30
    assert (line_total(1.00, 25), line_total(1.00, 50)) == (20.00, 37.50)
