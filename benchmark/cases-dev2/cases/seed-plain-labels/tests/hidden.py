from seedbank.importer import import_file
from seedbank.labels import write_labels
from seedbank.store import Store


def test_import_and_labels(tmp_path):
    path = tmp_path / "theirs.csv"
    path.write_text("name,packets,year\nMint,1,2024\nMint (organic),2,2024\nmint,4,2024\n")
    ours = Store(tmp_path / "ours.csv")
    assert import_file(ours, path) == 2
    assert [r["packets"] for r in ours.rows] == [5, 2]
    assert write_labels([r["name"] for r in ours.rows], tmp_path) == ["mint-organic.txt", "mint.txt"]
