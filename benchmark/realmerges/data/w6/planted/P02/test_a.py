import io
import os

import pytest

from identify import identify


@pytest.mark.parametrize(
    ('s', 'expected'),
    (
        (b'#!/usr/bin/env -S LC_ALL=C python3', ('python3',)),
        (b'#!/usr/bin/env -S A=1 B=2 bash -e', ('bash', '-e')),
        (b'#!/usr/bin/env -S awk -v x=1 -f', ('awk', '-v', 'x=1', '-f')),
        (b'#!/usr/bin/env -S A=1', ()),
    ),
)
def test_parse_shebang(s, expected):
    assert identify.parse_shebang(io.BytesIO(s)) == expected


def test_tags_from_path(tmp_path):
    path = tmp_path / 'script'
    path.write_text('#!/usr/bin/env -S LC_ALL=C python3\n')
    os.chmod(path, 0o755)
    assert identify.tags_from_path(str(path)) == {
        'file', 'executable', 'text', 'python', 'python3',
    }
