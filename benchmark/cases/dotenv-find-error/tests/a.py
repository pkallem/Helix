import pytest

import dotenv


def test_error_names_the_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError, match="absent.env") as e:
        dotenv.find_dotenv("absent.env", raise_error_if_not_found=True, usecwd=True)
    assert tmp_path.name in str(e.value)
