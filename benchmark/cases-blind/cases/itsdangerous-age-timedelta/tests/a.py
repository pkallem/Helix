from datetime import timedelta

import pytest

from itsdangerous import SignatureExpired, TimedSerializer, TimestampSigner


class Clock(TimestampSigner):
    now = 1_700_000_000

    def get_timestamp(self):
        return self.now


def test_timedelta(monkeypatch):
    signer = Clock("secret")
    signed = signer.sign("value")
    token = TimedSerializer("secret", signer=Clock).dumps([1])
    monkeypatch.setattr(Clock, "now", Clock.now + 90)
    assert signer.unsign(signed, max_age=timedelta(minutes=2)) == b"value"
    assert signer.validate(signed, max_age=timedelta(minutes=1)) is False
    assert signer.unsign(signed, max_age=90) == b"value"
    serializer = TimedSerializer("secret", signer=Clock)
    assert serializer.loads(token, max_age=timedelta(minutes=2)) == [1]
    with pytest.raises(SignatureExpired):
        serializer.loads(token, max_age=timedelta(minutes=1))
