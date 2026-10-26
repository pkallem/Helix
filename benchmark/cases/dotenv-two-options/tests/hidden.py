import dotenv
from dotenv.prefix import load_prefixed


def test_both(tmp_path, monkeypatch):
    monkeypatch.setenv("ZZ_ONE", "0")
    path = tmp_path / ".env"
    path.write_text("ZZ_ONE=1\n")
    assert load_prefixed(path, "ZZ_") == {}
    assert dotenv.get_key(path, "ZZ_TWO", default="d") == "d"
