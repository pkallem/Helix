from kiln.config import load


def test_environment_for_key_with_dash(tmp_path, monkeypatch):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\nmax-size = 10\n")
    monkeypatch.setenv("KILN_MAX_SIZE", "99")
    assert load(path)["max_size"] == "99"
