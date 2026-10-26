def slug(name):
    """'  Tomato  Roma' -> 'tomato-roma'"""
    return "-".join(name.lower().split())
