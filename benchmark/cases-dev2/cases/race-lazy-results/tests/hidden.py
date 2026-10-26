from racebook.announcer import announce


def test_announcement_of_a_file(results_file):
    assert "3 runners have finished, Tom leads." in announce(results_file)


def test_median_of_a_file(results_file):
    assert announce(results_file).endswith("Half of them took 0:41:05 or less.")
