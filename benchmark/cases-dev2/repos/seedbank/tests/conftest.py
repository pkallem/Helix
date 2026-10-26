import pytest

from seedbank.cli import main


@pytest.fixture
def run(tmp_path, capsys):
    """Runs a command on a drawer of its own: (exit code, output lines)."""
    def call(*argv):
        code = main(["--file", str(tmp_path / "seeds.csv"), *argv])
        return code, capsys.readouterr().out.splitlines()
    return call
