import dotenv


def test_missing_file_is_none(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert dotenv.find_dotenv(".surely-not-there", usecwd=True) is None
    assert dotenv.load_dotenv(tmp_path / "missing") is False
