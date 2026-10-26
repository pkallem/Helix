import sys

import pytest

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


def _expression(tmp_path, source):
    return _traceback(tmp_path, source).trace.stacks[0].frames[-1].expression


def test_expression(tmp_path):
    assert _expression(tmp_path, "total = 5 + (1 / 0)\n") == "1 / 0"


def test_expression_on_several_lines(tmp_path):
    assert _expression(tmp_path, "x = int(\n    'a'\n)\n") == "int(\n    'a'\n)"


def test_expression_with_other_scripts(tmp_path):
    source = 'names = ["日本", "é"] + [int("größe")] + ["last"]\n'
    assert _expression(tmp_path, source) == 'int("größe")'
