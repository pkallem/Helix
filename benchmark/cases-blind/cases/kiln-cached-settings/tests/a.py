import configparser

from kiln.config import load


def test_parsed_once(tmp_path, monkeypatch):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\nname = garden\n")
    reads = []
    original = configparser.ConfigParser.read
    monkeypatch.setattr(configparser.ConfigParser, "read", lambda self, p: reads.append(p) or original(self, p))
    assert [load(path)["name"] for _ in range(3)] == ["garden"] * 3
    assert len(reads) == 1
