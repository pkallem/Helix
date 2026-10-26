from types import SimpleNamespace
from urllib.parse import parse_qs

from authlib.oauth2.rfc7523 import ClientSecretJWT

AUTH = SimpleNamespace(client_id="client", client_secret="s" * 48)
URL = "https://provider.test/token"


def _resources(method, body):
    _, _, body = method(AUTH, "POST", URL, {}, body)
    params = parse_qs(body)
    assert len(params["client_assertion"]) == 1
    return params.get("resource", [])


def test_resource_is_added_to_those_of_the_request():
    method = ClientSecretJWT(URL, resource="https://api.test/a")
    body = "grant_type=client_credentials"
    assert _resources(method, body) == ["https://api.test/a"]
    body += "&resource=https%3A%2F%2Fapi.test%2Fb"
    assert sorted(_resources(method, body)) == [
        "https://api.test/a",
        "https://api.test/b",
    ]


def test_no_resource():
    assert _resources(ClientSecretJWT(URL), "grant_type=client_credentials") == []
