import io

import pytest

from rich.console import Console
from rich.status import Status


def _refresh_rate(**kwargs):
    status = Status("Working", console=Console(file=io.StringIO()), **kwargs)
    return status._live.refresh_per_second


def test_default_matches_the_spinner():
    assert _refresh_rate() == pytest.approx(12.5)
    assert _refresh_rate(spinner="line") == pytest.approx(1 / 0.13)


def test_speed_of_the_spinner():
    assert _refresh_rate(speed=2.0) == pytest.approx(25.0)


def test_explicit_rate():
    assert _refresh_rate(refresh_per_second=4) == 4
