from hashlib import sha1
from io import BytesIO

from werkzeug.datastructures import FileStorage


class Pipe:
    """A stream that can only be read once."""

    def __init__(self, data):
        self.read = BytesIO(data).read

    def seekable(self):
        return False


def test_save_after_read():
    storage = FileStorage(BytesIO(b"one\ntwo"), "file.txt")
    assert sha1(storage.read()).hexdigest() == sha1(b"one\ntwo").hexdigest()
    dst = BytesIO()
    storage.save(dst)
    assert dst.getvalue() == b"one\ntwo"


def test_save_twice(tmp_path):
    storage = FileStorage(BytesIO(b"one\ntwo"), "file.txt")
    storage.save(tmp_path / "1")
    storage.save(tmp_path / "2")
    assert (tmp_path / "1").read_bytes() == (tmp_path / "2").read_bytes() == b"one\ntwo"


def test_stream_without_seek():
    dst = BytesIO()
    FileStorage(Pipe(b"data"), "file.txt").save(dst)
    assert dst.getvalue() == b"data"
