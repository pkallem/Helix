from shopkit.config import load


def test_both_settings():
    s = load({"SHOP_LOW_STOCK": "9", "SHOP_MAX_LOGINS": "7", "SHOP_REPORT_LIMIT": "2"})
    assert (s.low_stock_threshold, s.max_logins, s.report_limit) == (9, 7, 2)
