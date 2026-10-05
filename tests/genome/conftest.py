import pytest
from genome_kit import Repo


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "r")
