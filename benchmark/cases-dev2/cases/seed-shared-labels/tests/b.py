from seedbank.importer import import_file
from seedbank.store import Store


def test_import(tmp_path):
    path = tmp_path / "theirs.csv"
    path.write_text("name,packets,year\nbasil  GENOVESE,2,2024\nBasil Genovese (organic),4,2024\nMint,1,2024\n")
    ours = Store(tmp_path / "ours.csv")
    ours.add("Basil Genovese", 3, 2024)
    assert import_file(ours, path) == 2
    assert [(r["name"], r["packets"]) for r in ours.rows] == [
        ("Basil Genovese", 5), ("Basil Genovese (organic)", 4), ("Mint", 1)]
