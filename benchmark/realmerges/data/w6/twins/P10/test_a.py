import io
import sys

import pytest

from rich.console import Console
from rich.traceback import Traceback

pytestmark = pytest.mark.skipif(
    sys.version_info < (3, 11), reason="positions are not available"
)


def _traceback(tmp_path, source):
    path = tmp_path / "example.py"
    path.write_text(source, encoding="utf-8")
    try:
        exec(compile(source, str(path), "exec"), {})
    except Exception as exc:
        # leave out the frame of this function
        return Traceback.from_exception(type(exc), exc, exc.__traceback__.tb_next)


def _underlined(traceback):
    console = Console(
        file=io.StringIO(), force_terminal=True, color_system="truecolor", width=100
    )
    return "".join(
        segment.text
        for segment in console.render(traceback)
        if segment.style is not None and segment.style.underline
    )


def test_error_range_ascii(tmp_path):
    source = 'names = ["a"] + list(1 / 0)\n'
    assert _underlined(_traceback(tmp_path, source)) == "1 / 0"


def test_error_range_after_wide_characters(tmp_path):
    source = 'names = ["日本", "é"] + list(1 / 0) + ["last"]\n'
    assert _underlined(_traceback(tmp_path, source)) == "1 / 0"


def test_error_range_contains_wide_characters(tmp_path):
    source = 'value = [int("日本"), "last"]\n'
    assert _underlined(_traceback(tmp_path, source)) == 'int("日本")'
