import os

from identify import identify


def _script(tmp_path, shebang):
    path = tmp_path / 'script'
    path.write_text(shebang + '\necho hello\n')
    os.chmod(path, 0o755)
    return str(path)


def test_variables(tmp_path):
    path = _script(tmp_path, '#!/usr/bin/env -S LC_ALL=C PYTHONPATH=lib python3')
    assert identify.shebang_variables_from_file(path) == {
        'LC_ALL': 'C', 'PYTHONPATH': 'lib',
    }


def test_arguments_of_the_interpreter_are_not_variables(tmp_path):
    path = _script(tmp_path, '#!/usr/bin/env -S awk -v x=1 -f')
    assert identify.shebang_variables_from_file(path) == {}


def test_plain_shebang(tmp_path):
    path = _script(tmp_path, '#!/bin/sh')
    assert identify.shebang_variables_from_file(path) == {}
