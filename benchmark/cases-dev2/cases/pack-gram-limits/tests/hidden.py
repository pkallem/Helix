import pytest

from packmule.parcel import Parcel
from packmule.quotes import cheapest
from packmule.services import accepts, load_service, service_codes
from packmule.settings import read_settings


def test_every_service_takes_a_book():
    for code in service_codes():
        assert accepts(load_service(code), Parcel(1.2))


def test_locker_limit():
    assert load_service("locker")["max_weight"] == 10000
    assert cheapest(Parcel(10), read_settings()) == "locker"
