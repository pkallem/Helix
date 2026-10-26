"""Settings, read from the environment once at start-up."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # storage
    database: str = ":memory:"

    # sessions: how long a login stays valid, in seconds
    session_ttl: int = 1800

    # orders
    currency: str = "USD"

    # reporting
    report_limit: int = 10


def load(env=None) -> Settings:
    env = os.environ if env is None else env
    values = {}

    if "SHOP_DATABASE" in env:
        values["database"] = env["SHOP_DATABASE"]

    if "SHOP_SESSION_TTL" in env:
        values["session_ttl"] = int(env["SHOP_SESSION_TTL"])

    if "SHOP_CURRENCY" in env:
        values["currency"] = env["SHOP_CURRENCY"].upper()

    if "SHOP_REPORT_LIMIT" in env:
        values["report_limit"] = int(env["SHOP_REPORT_LIMIT"])

    return Settings(**values)
