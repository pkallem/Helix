import pytest

ROWS = [
    (12, "Noor", "Harriers", "0:41:05"),
    (7, "Tom", "Harriers", "0:39:58"),
    (31, "Lea", "Striders", "0:44:30"),
]


@pytest.fixture
def results_file(tmp_path):
    path = tmp_path / "10k.tsv"
    path.write_text("".join("\t".join(map(str, row)) + "\n" for row in ROWS))
    return path
