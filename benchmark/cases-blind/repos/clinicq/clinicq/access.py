"""Who may do what."""


class Refused(Exception):
    pass


ROLES = {
    "doctor": {"see_patient", "book", "cancel"},
    "reception": {"see_patient", "edit_patient", "book", "cancel"},
    "cleaner": set(),
}


def require(role, action):
    if action not in ROLES.get(role, ()):
        raise Refused(f"{role} may not {action}")
