import dotenv


def test_default(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\nB\nC=\n")
    assert dotenv.get_key(path, "A", default="x") == "1"
    assert dotenv.get_key(path, "B", default="x") == "x"
    assert dotenv.get_key(path, "C", default="x") == ""
    assert dotenv.get_key(path, "D", default="x") == "x"
    assert dotenv.get_key(path, "D") is None
