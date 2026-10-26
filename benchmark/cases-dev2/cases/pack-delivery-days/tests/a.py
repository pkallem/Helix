from packmule.services import delivery_time, load_service


def test_delivery_time():
    assert delivery_time(load_service("ground")) == "4 days"
    assert delivery_time(load_service("express")) == "1 day"
    assert delivery_time({"name": "Pigeon"}) == "unknown"
