import json

import pytest

from packmule.parcel import Parcel
from packmule.quotes import NotAccepted, quote
from packmule.settings import read_settings


def test_quote():
    assert quote(Parcel(2), "ground", read_settings()) == 5.0
    assert quote(Parcel(1, (50, 50, 20)), "express", read_settings()) == 24.0


def test_too_heavy():
    with pytest.raises(NotAccepted):
        quote(Parcel(25), "express", read_settings())


def test_settings_file(tmp_path):
    path = tmp_path / "shop.json"
    path.write_text(json.dumps({"fuel_percent": 10}))
    assert quote(Parcel(2), "ground", read_settings(path)) == 5.5
