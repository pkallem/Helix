from io import StringIO

import click


def _bar(**kwargs):
    return click.progressbar(file=StringIO(), show_pos=True, **kwargs)


def test_position_of_a_finished_bar():
    with _bar(length=10, show_percent=True) as bar:
        bar.update(7)
        assert "7/10" in bar.format_progress_line()
        bar.finish()
        assert bar.format_pct() == "100%"
        assert bar.format_pos() == "10/10"


def test_unknown_length_keeps_the_position():
    with _bar(iterable=(c for c in "abc")) as bar:
        bar.update(2)
        bar.finish()
        assert bar.format_pos() == "2"
