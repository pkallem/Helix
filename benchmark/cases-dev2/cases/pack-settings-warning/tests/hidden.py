import json

import pytest

from packmule.parcel import Parcel
from packmule.quotes import quote
from packmule.settings import SettingsError, read_settings


def test_insurance_with_checked_settings(tmp_path):
    path = tmp_path / "shop.json"
    path.write_text(json.dumps({"insurance_threshold": 50, "fuel_percent": 10}))
    assert quote(Parcel(2, value=200), "ground", read_settings(path)) == 7.5
    path.write_text(json.dumps({"insurance_threshold": 50, "fuel_percentage": 10}))
    with pytest.raises(SettingsError):
        read_settings(path)
