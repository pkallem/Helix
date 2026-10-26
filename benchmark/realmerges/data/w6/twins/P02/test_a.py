import os

import pytest

from identify import identify


@pytest.mark.parametrize(
    ('shebang', 'expected'),
    (
        ('#!/usr/bin/env -S LC_ALL=C python3', {'python', 'python3'}),
        ('#!/usr/bin/env -S A=1 B=2 bash -e', {'shell', 'bash'}),
        ('#!/usr/bin/env -S python3 x=1', {'python', 'python3'}),
        ('#!/usr/bin/env -S A=1', set()),
    ),
)
def test_tags_from_path(tmp_path, shebang, expected):
    path = tmp_path / 'script'
    path.write_text(shebang + '\n')
    os.chmod(path, 0o755)
    assert identify.tags_from_path(str(path)) == {
        'file', 'executable', 'text', *expected,
    }
