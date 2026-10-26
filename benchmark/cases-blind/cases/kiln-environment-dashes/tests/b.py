from kiln.config import load


def test_dashes(tmp_path):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\nmax-size = 10\nmin_size = 2\nname = my-site\n")
    config = load(path)
    assert (config["max_size"], config["min_size"], config["name"]) == ("10", "2", "my-site")
    assert "max-size" not in config
