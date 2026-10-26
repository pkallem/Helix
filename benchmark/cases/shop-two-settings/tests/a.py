from shopkit.config import Settings, load
from shopkit.reports import low_stock_report


def test_threshold(conn):
    assert low_stock_report(conn, Settings()) == ["LAMP"]
    assert low_stock_report(conn, load({"SHOP_LOW_STOCK": "60"})) == ["LAMP", "MUG"]
