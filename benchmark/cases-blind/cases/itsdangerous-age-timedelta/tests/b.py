import pytest

from itsdangerous import BadSignature, TimestampSigner


class Clock(TimestampSigner):
    now = 1_700_000_000

    def get_timestamp(self):
        return self.now


def test_age(monkeypatch):
    signer = Clock("secret")
    signed = signer.sign("value")
    assert signer.age(signed) == 0
    monkeypatch.setattr(Clock, "now", Clock.now + 90)
    assert signer.age(signed) == 90
    with pytest.raises(BadSignature):
        signer.age(signed + b"x")
