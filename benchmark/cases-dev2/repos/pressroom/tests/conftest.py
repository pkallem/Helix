import json

import pytest

from pressroom import load_site


@pytest.fixture
def make_site(tmp_path):
    def make(**config):
        (tmp_path / "pages").mkdir(exist_ok=True)
        (tmp_path / "pages" / "harbour.txt").write_text(
            "title: The harbour reopens after a long winter of repairs\ndate: 2026-03-09\n---\nBoats are back.\n")
        (tmp_path / "site.json").write_text(json.dumps({"base_url": "https://news.example/", **config}))
        return load_site(tmp_path)
    return make
