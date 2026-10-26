from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass
class Page:
    slug: str
    meta: dict = field(default_factory=dict)
    body: str = ""


def parse(slug: str, text: str) -> Page:
    """`key: value` lines, a line with three dashes, then the body."""
    head, _, body = text.partition("\n---\n")
    meta = {}
    for line in head.splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    if "date" in meta:
        meta["date"] = date.fromisoformat(meta["date"])
    return Page(slug, meta, body.strip())
