from pathlib import Path

from .config import read_config
from .page import parse
from .render import render


class Site:
    def __init__(self, config, pages):
        self.config = config
        self.pages = pages

    def link(self, page) -> str:
        return self.config["base_url"] + page.slug + ".html"

    def html(self, page, template="page") -> str:
        return render(template, {**page.meta, "body": page.body, "link": self.link(page)})


def load_site(root) -> Site:
    pages = [parse(p.stem, p.read_text()) for p in sorted((Path(root) / "pages").glob("*.txt"))]
    return Site(read_config(root), pages)
