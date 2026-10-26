import os

from dotenv.prefix import load_prefixed


def test_load_prefixed(tmp_path, monkeypatch):
    for name in ("APP_A", "APP_B", "APP_C", "OTHER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_B", "kept")
    path = tmp_path / ".env"
    path.write_text("APP_A=1\nAPP_B=2\nAPP_C\nOTHER=3\n")
    assert load_prefixed(path, "APP_") == {"APP_A": "1"}
    assert os.environ["APP_A"] == "1" and os.environ["APP_B"] == "kept"
    assert "OTHER" not in os.environ
    monkeypatch.delenv("APP_A")
