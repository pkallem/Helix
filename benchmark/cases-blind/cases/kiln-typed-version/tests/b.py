from kiln.config import load
from kiln.release import archive_name


def test_version_in_name(tmp_path):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\nname = garden\nversion = 1.10\n")
    assert archive_name(load(path)) == "garden-1.10.zip"
    path.write_text("[kiln]\nname = garden\n")
    assert archive_name(load(path)) == "garden.zip"
