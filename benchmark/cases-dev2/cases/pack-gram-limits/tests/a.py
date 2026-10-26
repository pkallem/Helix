from packmule.parcel import Parcel
from packmule.services import accepts, load_service


def test_limits_are_in_grams():
    ground = load_service("ground")
    assert ground["max_weight"] == 30000 and load_service("express")["max_weight"] == 20000
    assert accepts(ground, Parcel(30)) and not accepts(ground, Parcel(30.1))
