from racebook.announcer import announce


def test_median_without_those_who_gave_up(tmp_path):
    path = tmp_path / "10k.tsv"
    path.write_text("8\tKim\t\tDNF\n7\tTom\tHarriers\t0:39:58\n9\tUma\t\t0:50:00\n")
    assert announce(path) == "2 runners have finished, Tom leads. Half of them took 0:39:58 or less."
