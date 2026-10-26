import base64
import json

from authlib.oauth2.rfc7523 import JWTBearerGrant
from authlib.oauth2.rfc7523 import client_secret_jwt_sign

SECRET = "a-secret-that-is-long-enough-for-hs256"


def _payload(assertion):
    payload = assertion.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def test_claims_of_the_caller_are_not_changed():
    claims = {"foo": "bar"}
    assertion = client_secret_jwt_sign(
        SECRET, "client-id", "https://provider.test/token", claims=claims
    )
    assert _payload(assertion)["foo"] == "bar"
    assert _payload(assertion)["jti"]
    assert claims == {"foo": "bar"}


def test_shared_claims_get_a_new_jti_each_time():
    claims = {}
    sent = [
        _payload(
            JWTBearerGrant.sign(
                SECRET, "issuer", "audience", claims=claims, header={"alg": "HS256"}
            )
        )
        for _ in range(2)
    ]
    assert sent[0]["jti"] != sent[1]["jti"]


def test_own_jti_is_kept():
    assertion = JWTBearerGrant.sign(
        SECRET, "issuer", "audience", claims={"jti": "x"}, header={"alg": "HS256"}
    )
    assert _payload(assertion)["jti"] == "x"
