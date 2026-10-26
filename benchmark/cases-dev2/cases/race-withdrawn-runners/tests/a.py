from racebook.results import load_results


def test_runner_who_gave_up(tmp_path):
    path = tmp_path / "10k.tsv"
    path.write_text("7\tTom\tHarriers\t0:39:58\n8\tKim\t\tDNF\n")
    assert [r.runner for r in load_results(path)] == ["Tom"]
