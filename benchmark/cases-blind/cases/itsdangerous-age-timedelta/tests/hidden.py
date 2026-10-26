from datetime import timedelta

from itsdangerous import TimestampSigner


class Clock(TimestampSigner):
    now = 1_700_000_000

    def get_timestamp(self):
        return self.now


def test_age_agrees_with_max_age(monkeypatch):
    signer = Clock("secret")
    signed = signer.sign("value")
    monkeypatch.setattr(Clock, "now", Clock.now + 61)
    age = timedelta(seconds=signer.age(signed))
    assert signer.validate(signed, max_age=age)
    assert not signer.validate(signed, max_age=age - timedelta(seconds=1))
