"""Settings of a project."""

import configparser

DEFAULTS = {"name": "project", "jobs": "2", "out": "dist"}


def load(path):
    """The settings in the ``[kiln]`` section of an ini file, on top of the defaults."""
    parser = configparser.ConfigParser()
    parser.read(path)

    values = dict(DEFAULTS)
    if parser.has_section("kiln"):
        values.update(parser["kiln"])

    return values
