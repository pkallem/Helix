import json

import pytest

from packmule.settings import SettingsError, read_settings


@pytest.mark.parametrize("key", ["fuel_percentage", "fuel"])
def test_near_miss(tmp_path, key):
    path = tmp_path / "shop.json"
    path.write_text(json.dumps({key: 8}))
    with pytest.raises(SettingsError, match="did you mean fuel_percent"):
        read_settings(path)
    path.write_text(json.dumps({"shop": "Nord"}))
    assert read_settings(path)["shop"] == "Nord"
