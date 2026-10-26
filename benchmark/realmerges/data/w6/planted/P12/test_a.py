import pytest

from rich.spinner import Spinner


def test_interval_is_in_seconds():
    assert Spinner("dots").interval == pytest.approx(0.08)
    assert Spinner("line").interval == pytest.approx(0.13)


def test_animation_is_as_fast_as_before():
    spinner = Spinner("dots")
    frames = [spinner.render(n * 0.08 + 0.01).plain for n in range(4)]
    assert frames == list(spinner.frames[:4])


def test_speed():
    spinner = Spinner("dots", speed=2.0)
    spinner.render(0.0)
    assert spinner.render(0.09).plain == spinner.frames[2]
