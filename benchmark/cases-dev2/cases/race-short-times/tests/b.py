from racebook.limits import load_limits, within_limit
from racebook.results import load_results


def test_within_limit(results_file, tmp_path):
    path = tmp_path / "limits.txt"
    path.write_text("marathon 5:30:00\n10k 0:41:05\nparkrun 0:40\n")
    limits = load_limits(path)
    results = load_results(results_file)
    assert within_limit(results, limits["10k"]) == ["Noor", "Tom"]
    assert within_limit(results, limits["parkrun"]) == ["Tom"]
    assert len(within_limit(results, limits["marathon"])) == 3
