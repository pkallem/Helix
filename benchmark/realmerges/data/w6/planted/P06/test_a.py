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


def test_all_commands_with_their_path():
    walked = list(cli.walk_commands(click.Context(cli)))
    assert walked == [
        ("db", db),
        ("db init", init),
        ("db reset", reset),
        ("debug", debug),
    ]


def test_hidden_can_be_selected():
    walked = cli.walk_commands(click.Context(cli))
    assert [path for path, cmd in walked if cmd.hidden] == ["db reset", "debug"]


def test_empty_group():
    empty = click.Group("empty")
    assert list(empty.walk_commands(click.Context(empty))) == []
