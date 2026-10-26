import pytest

import dotenv
from dotenv.redact import blank_keys


def test_guard_and_redaction_coexist(tmp_path):
    path = tmp_path / ".env"
    path.write_text("TOKEN=secret\n")
    with pytest.raises(ValueError):
        dotenv.set_key(path, "TOKEN", "")
    assert blank_keys(path, ["TOKEN"]) == ["TOKEN"]
    assert "secret" not in path.read_text()
