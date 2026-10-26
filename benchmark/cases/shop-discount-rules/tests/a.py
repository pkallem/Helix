from shopkit import pricing


def test_cap(monkeypatch):
    assert pricing.MAX_DISCOUNT == 0.30
    monkeypatch.setattr(pricing, "bulk_discount", lambda quantity: 0.80)
    assert pricing.line_total(10.0, 1) == 7.00
