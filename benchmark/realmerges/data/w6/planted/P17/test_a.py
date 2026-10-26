from io import StringIO

import click


def test_finished_early():
    with click.progressbar(length=10, file=StringIO()) as bar:
        bar.update(7)
        assert bar.skipped == 0
        bar.finish()
    assert bar.skipped == 3


def test_all_steps_done():
    with click.progressbar(length=4, file=StringIO()) as bar:
        bar.update(4)
    assert bar.skipped == 0


def test_unknown_length():
    with click.progressbar((c for c in "abc"), file=StringIO()) as bar:
        bar.update(1)
        bar.finish()
    assert bar.length is None
    assert bar.skipped == 0
