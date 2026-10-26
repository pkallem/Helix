from sqlalchemy import Column
from sqlalchemy import Integer
from sqlalchemy import MetaData
from sqlalchemy import Table

from alembic.autogenerate import describe_diffs
from alembic.operations import ops


def test_tables_and_columns():
    table = Table("t", MetaData(), Column("x", Integer), schema="s")
    upgrade = ops.UpgradeOps(
        [
            ops.CreateTableOp.from_table(table),
            ops.AddColumnOp("t", Column("y", Integer)),
            ops.AlterColumnOp("t", "x", schema="s", modify_nullable=False),
        ]
    )
    assert describe_diffs(upgrade.as_diffs()) == [
        "add_table: s.t",
        "add_column: t.y",
        "modify_nullable: s.t.x",
    ]


def test_index():
    upgrade = ops.UpgradeOps([ops.CreateIndexOp("ix_x", "t", ["x"])])
    assert describe_diffs(upgrade.as_diffs()) == ["add_index: ix_x"]


def test_table_comments():
    upgrade = ops.UpgradeOps(
        [
            ops.CreateTableCommentOp("t", "new", existing_comment="old"),
            ops.DropTableCommentOp("u", existing_comment="old"),
        ]
    )
    assert describe_diffs(upgrade.as_diffs()) == [
        "add_table_comment: t (was 'old')",
        "remove_table_comment: u",
    ]
