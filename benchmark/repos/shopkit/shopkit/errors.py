class ShopError(Exception):
    """Base class for every error raised by shopkit."""


class OutOfStock(ShopError):
    pass


class AuthError(ShopError):
    pass


class InvalidOrder(ShopError):
    pass
