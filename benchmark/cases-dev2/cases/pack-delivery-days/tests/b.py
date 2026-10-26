import pytest

from packmule.parcel import Parcel
from packmule.quotes import NotAccepted, cheapest, quote
from packmule.settings import read_settings


def test_cheapest():
    assert quote(Parcel(5), "locker", read_settings()) == 4.5
    assert cheapest(Parcel(5), read_settings()) == "locker"
    assert cheapest(Parcel(12), read_settings()) == "ground"
    with pytest.raises(NotAccepted):
        cheapest(Parcel(31), read_settings())
