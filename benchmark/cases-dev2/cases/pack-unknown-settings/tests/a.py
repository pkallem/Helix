import json

import pytest

from packmule.settings import SettingsError, read_settings


def test_misspelt_setting(tmp_path):
    path = tmp_path / "shop.json"
    path.write_text(json.dumps({"fuel_percentage": 8, "currency": "SEK"}))
    with pytest.raises(SettingsError, match="fuel_percentage"):
        read_settings(path)
    path.write_text(json.dumps({"currency": "SEK"}))
    assert read_settings(path)["currency"] == "SEK"
