from sqlalchemy import Column
from sqlalchemy import create_engine
from sqlalchemy import func
from sqlalchemy import Index
from sqlalchemy import inspect
from sqlalchemy import Integer
from sqlalchemy import MetaData
from sqlalchemy import String
from sqlalchemy import Table

from alembic.migration import MigrationContext
from alembic.operations import Operations


def _indexes_after(change, *index_args):
    engine = create_engine("sqlite://")
    table = Table(
        "t",
        MetaData(),
        Column("id", Integer, primary_key=True),
        Column("a", String),
        Column("b", String),
    )
    for name, build in index_args:
        Index(name, *build(table))
    with engine.begin() as conn:
        table.create(conn)
        op = Operations(MigrationContext.configure(conn))
        with op.batch_alter_table(
            "t", copy_from=table, recreate="always"
        ) as batch_op:
            change(batch_op)
        rows = conn.exec_driver_sql(
            "select name from sqlite_master where type = 'index' order by name"
        )
        columns = [c["name"] for c in inspect(conn).get_columns("t")]
        return columns, [row[0] for row in rows]


def test_index_goes_with_its_column():
    assert _indexes_after(
        lambda batch_op: batch_op.drop_column("a"),
        ("ix_a", lambda t: [func.lower(t.c.a)]),
        ("ix_ab", lambda t: [t.c.a, t.c.b]),
        ("ix_b", lambda t: [t.c.b]),
    ) == (["id", "b"], ["ix_b"])


def test_indexes_are_kept_otherwise():
    assert _indexes_after(
        lambda batch_op: batch_op.alter_column("a", nullable=False),
        ("ix_a", lambda t: [func.lower(t.c.a)]),
        ("ix_b", lambda t: [t.c.b]),
    ) == (["id", "a", "b"], ["ix_a", "ix_b"])
