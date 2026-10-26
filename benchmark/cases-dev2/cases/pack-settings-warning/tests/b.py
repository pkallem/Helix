import json

from packmule.parcel import Parcel
from packmule.quotes import quote
from packmule.settings import read_settings


def test_insurance(tmp_path):
    path = tmp_path / "shop.json"
    path.write_text(json.dumps({"insurance_threshold": 100}))
    settings = read_settings(path)
    assert quote(Parcel(2, value=300), "ground", settings) == 8.0
    assert quote(Parcel(2, value=100), "ground", settings) == 5.0


def test_no_insurance_by_default():
    assert quote(Parcel(2, value=300), "ground", read_settings()) == 5.0
