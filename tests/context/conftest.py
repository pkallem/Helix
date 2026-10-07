import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "history"))
from repo_builder import Repo


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)
