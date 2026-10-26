"""Names and places of what a build produces."""

from pathlib import Path


def archive_name(config):
    return f"{config['name']}.zip"


def archive_path(config):
    return Path(config["out"]) / archive_name(config)


def workers(config):
    """Number of parallel jobs, at least one."""
    return max(1, int(config["jobs"]))
