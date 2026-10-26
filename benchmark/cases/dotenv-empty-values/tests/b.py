import dotenv
from dotenv.redact import blank_keys


def test_blank_keys(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# settings\nHOST=a\nTOKEN=secret\nKEY='k 1'\n")
    assert blank_keys(path, ["TOKEN", "KEY", "NOPE"]) == ["TOKEN", "KEY"]
    assert dotenv.dotenv_values(path) == {"HOST": "a", "TOKEN": "", "KEY": ""}
    assert path.read_text().startswith("# settings\nHOST=a\n")
