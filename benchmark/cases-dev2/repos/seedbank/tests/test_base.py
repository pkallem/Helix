from seedbank.labels import write_labels


def test_drawer(run):
    run("add", "Tomato Roma", "3", "2024")
    run("add", "Basil", "5", "2023")
    assert run("take", "Basil", "2") == (0, ["3 left"])
    assert run("list") == (0, ["Basil\t3\t2023", "Tomato Roma\t3\t2024"])
    assert run("take", "Basil", "9")[0] == 1
    assert run("take", "Mint")[0] == 1


def test_labels(tmp_path):
    assert write_labels(["Tomato  Roma", "Basil"], tmp_path) == ["basil.txt", "tomato-roma.txt"]
    assert (tmp_path / "tomato-roma.txt").read_text() == "TOMATO ROMA\n"
