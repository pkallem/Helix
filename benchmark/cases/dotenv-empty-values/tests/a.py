import pytest

import dotenv


def test_empty_value_is_refused(tmp_path):
    path = tmp_path / ".env"
    path.write_text("PASSWORD=x\n")
    with pytest.raises(ValueError):
        dotenv.set_key(path, "PASSWORD", "")
    assert path.read_text() == "PASSWORD=x\n"
    dotenv.set_key(path, "PASSWORD", "", allow_empty=True)
    assert dotenv.dotenv_values(path) == {"PASSWORD": ""}
