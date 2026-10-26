import base64
import json

from authlib.oauth2.rfc7521 import AssertionClient
from authlib.oauth2.rfc7523 import JWTBearerGrant


class RecordingClient(AssertionClient):
    ASSERTION_METHODS = {JWTBearerGrant.GRANT_TYPE: JWTBearerGrant.sign}
    DEFAULT_GRANT_TYPE = JWTBearerGrant.GRANT_TYPE

    def _refresh_token(self, data):
        payload = data["assertion"].split(".")[1]
        payload += "=" * (-len(payload) % 4)
        self.sent = json.loads(base64.urlsafe_b64decode(payload))


def _client(**kwargs):
    return RecordingClient(
        None,
        "https://provider.test/token",
        issuer="issuer",
        subject="subject",
        key="a-secret-that-is-long-enough-for-hs256",
        header={"alg": "HS256"},
        **kwargs,
    )


def test_assertion_id_is_the_jti_that_was_sent():
    client = _client(claims={"foo": "bar"})
    assert client.assertion_id is None
    client.refresh_token()
    assert client.sent["foo"] == "bar"
    assert client.assertion_id
    assert client.assertion_id == client.sent["jti"]


def test_new_id_for_each_assertion():
    client = _client()
    client.refresh_token()
    first = client.assertion_id
    client.refresh_token()
    assert client.assertion_id == client.sent["jti"] != first


def test_own_jti():
    client = _client(claims={"jti": "my-id"})
    client.refresh_token()
    assert client.assertion_id == "my-id"
