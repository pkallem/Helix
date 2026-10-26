import click


@click.group()
def cli():
    """Example."""


@cli.group()
def db():
    """Manage the database."""


@db.command()
def init():
    """Create the tables."""


@db.command(hidden=True)
def reset():
    """Drop all tables."""


@cli.command(hidden=True)
def debug():
    """Show internals."""


def test_hidden_commands_are_not_listed():
    assert cli.list_commands(click.Context(cli)) == ["db"]
    assert db.list_commands(click.Context(db)) == ["init"]


def test_hidden_command_can_still_be_used():
    assert cli.get_command(click.Context(cli), "debug") is debug
