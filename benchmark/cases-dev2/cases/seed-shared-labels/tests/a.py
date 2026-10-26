from seedbank.labels import write_labels
from seedbank.names import slug


def test_remarks_are_left_out(tmp_path):
    assert slug("Kale (from Anna) Red") == "kale-red"
    assert write_labels(["Basil", "Basil (organic)"], tmp_path) == ["basil.txt"]
