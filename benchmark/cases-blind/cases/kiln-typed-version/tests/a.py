from kiln.config import load


def test_types(tmp_path):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\njobs = 4\ntimeout = 2.5\nminify = No\nwatch = on\ntheme = dark\n")
    config = load(path)
    assert config["jobs"] == 4 and isinstance(config["jobs"], int)
    assert config["timeout"] == 2.5
    assert config["minify"] is False and config["watch"] is True
    assert config["theme"] == "dark"
    assert config["out"] == "dist"
