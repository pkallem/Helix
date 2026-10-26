from packmule.parcel import Parcel
from packmule.quotes import cheapest
from packmule.services import delivery_time, load_service, service_codes
from packmule.settings import read_settings


def test_delivery_time_of_every_service():
    times = {code: delivery_time(load_service(code)) for code in service_codes()}
    assert times == {"express": "1 day", "ground": "4 days", "locker": "unknown"}
    assert cheapest(Parcel(10), read_settings()) == "locker"
