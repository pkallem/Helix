from racebook.results import load_results


def test_first_result_before_the_rest(tmp_path):
    path = tmp_path / "live.tsv"
    path.write_text("7\tTom\tHarriers\t0:39:58\nstill being writ")
    assert next(load_results(path)).runner == "Tom"
