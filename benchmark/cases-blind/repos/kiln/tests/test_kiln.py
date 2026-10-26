from pathlib import Path

import pytest

from kiln import Runner, UnknownTask, needs
from kiln.config import load
from kiln.main import build
from kiln.release import archive_path, workers


class Site:
    def __init__(self):
        self.log = []

    def do_clean(self, config):
        self.log.append("clean")

    @needs("clean")
    def do_pages(self, config):
        self.log.append(f"pages into {config['out']}")

    @needs("clean", "pages")
    def do_pack_up(self, config):
        self.log.append("pack")


@pytest.fixture
def ini(tmp_path):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\nname = garden\njobs = 4\n")
    return path


def test_order(ini):
    site = Site()
    assert build(site, ini, "pack-up") == ["clean", "pages", "pack-up"]
    assert site.log == ["clean", "pages into dist", "pack"]


def test_unknown(ini):
    with pytest.raises(UnknownTask):
        Runner(Site(), load(ini)).run("deploy")


def test_release(ini, tmp_path):
    assert archive_path(load(ini)) == Path("dist/garden.zip")
    assert workers(load(ini)) == 4
    assert workers(load(tmp_path / "missing.ini")) == 2
