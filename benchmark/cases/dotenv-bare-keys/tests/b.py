from dotenv.template import missing_keys


def test_missing_keys(tmp_path):
    (tmp_path / ".env.example").write_text("TOKEN\nHOST=localhost\nPORT=\nDEBUG\n")
    (tmp_path / ".env").write_text("HOST=example.org\nDEBUG=1\n")
    assert missing_keys(tmp_path / ".env", tmp_path / ".env.example") == ["TOKEN", "PORT"]


def test_nothing_missing(tmp_path):
    (tmp_path / ".env.example").write_text("A\n")
    (tmp_path / ".env").write_text("A=1\n")
    assert missing_keys(tmp_path / ".env", tmp_path / ".env.example") == []
