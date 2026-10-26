"""Shipping services. Each JSON file in services/ describes one."""
import json
from pathlib import Path

FOLDER = Path(__file__).parent / "services"


def service_codes():
    return sorted(p.stem for p in FOLDER.glob("*.json"))


def load_service(code):
    return json.loads((FOLDER / f"{code}.json").read_text())


def accepts(service, parcel):
    return parcel.weight_kg <= service["max_weight"]
