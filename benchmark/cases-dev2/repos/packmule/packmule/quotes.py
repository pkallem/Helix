from .services import accepts, load_service


class NotAccepted(Exception):
    pass


def quote(parcel, code, settings):
    """Price of sending a parcel with a service."""
    service = load_service(code)
    if not accepts(service, parcel):
        raise NotAccepted(f"{service['name']} does not take this parcel")
    price = service["base"] + service["per_kg"] * parcel.billable_kg(settings["volumetric_divisor"])
    price *= 1 + settings["fuel_percent"] / 100
    return round(price, 2)
