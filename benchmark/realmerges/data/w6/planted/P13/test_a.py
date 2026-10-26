from io import BytesIO

from werkzeug.datastructures import FileStorage


def test_header_is_split_off():
    storage = FileStorage(BytesIO(b"id,name\n1,a\n2,b\n"), "data.csv")
    dst = BytesIO()
    assert storage.save_rows(dst) == b"id,name\n"
    assert dst.getvalue() == b"1,a\n2,b\n"


def test_save_rows_to_path(tmp_path):
    storage = FileStorage(BytesIO(b"id\n1\n"), "data.csv")
    storage.save_rows(tmp_path / "rows.csv")
    assert (tmp_path / "rows.csv").read_bytes() == b"1\n"


def test_only_a_header():
    dst = BytesIO()
    assert FileStorage(BytesIO(b"id\n")).save_rows(dst) == b"id\n"
    assert dst.getvalue() == b""
