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
    ctx = click.Context(cli)
    assert cli.list_commands(ctx, include_hidden=False) == ["db"]
    assert db.list_commands(ctx, include_hidden=False) == ["init"]


def test_all_commands_are_listed_by_default():
    assert cli.list_commands(click.Context(cli)) == ["db", "debug"]


def test_hidden_command_can_still_be_used():
    assert cli.get_command(click.Context(cli), "debug") is debug
