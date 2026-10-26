"""Settings of a shop: the defaults below, overridden by a JSON file."""
import json

DEFAULTS = {
    "currency": "EUR",
    "fuel_percent": 0,
    "volumetric_divisor": 5000,
}


def read_settings(path=None):
    settings = dict(DEFAULTS)
    if path is not None:
        with open(path) as f:
            settings.update(json.load(f))
    return settings
