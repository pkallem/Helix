from seedbank.labels import write_labels
from seedbank.names import slug


def test_plain_names(tmp_path):
    assert slug("Crème d'Été (organic)") == "creme-d-ete-organic"
    assert write_labels(["Basil (organic)", "Basil"], tmp_path) == ["basil-organic.txt", "basil.txt"]
