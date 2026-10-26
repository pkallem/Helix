import json
from pathlib import Path


def read_config(root) -> dict:
    """site.json of a site: `title` and `base_url`, the address of the front page."""
    config = json.loads((Path(root) / "site.json").read_text())
    config.setdefault("title", "Untitled")
    return config
