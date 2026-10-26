from authlib.common.urls import add_params_to_qs
from authlib.common.urls import add_params_to_uri


def test_present_parameter_is_replaced():
    assert add_params_to_qs("state=1&code=x", [("state", "2")]) == "code=x&state=2"
    uri = add_params_to_uri("https://client.test/cb?state=1", {"state": "2"})
    assert uri == "https://client.test/cb?state=2"


def test_other_parameters_are_kept():
    assert add_params_to_qs("a=1&a=2", [("b", "3")]) == "a=1&a=2&b=3"
    assert add_params_to_qs("", [("a", "1"), ("a", "2")]) == "a=1&a=2"
