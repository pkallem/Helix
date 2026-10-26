from pathlib import Path

from .names import slug


def write_labels(names, folder):
    """One text file per label, for the label printer. Returns the file names."""
    written = set()
    for name in names:
        path = Path(folder) / f"{slug(name)}.txt"
        path.write_text(slug(name).replace("-", " ").upper() + "\n")
        written.add(path.name)
    return sorted(written)
