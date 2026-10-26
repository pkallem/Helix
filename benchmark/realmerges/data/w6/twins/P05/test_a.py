from alembic.operations import ops


def test_removed_comment_is_in_the_diff():
    op = ops.DropTableCommentOp("t", existing_comment="old", schema="s")
    directive, table, existing_comment = op.to_diff_tuple()
    assert directive == "remove_table_comment"
    assert (table.name, table.schema) == ("t", "s")
    assert existing_comment == "old"


def test_same_form_as_added_comment():
    add = ops.CreateTableCommentOp("t", "new", existing_comment="old")
    drop = ops.DropTableCommentOp("t", existing_comment="old")
    diffs = ops.UpgradeOps([add, drop]).as_diffs()
    assert [len(diff) for diff in diffs] == [3, 3]
    assert [diff[2] for diff in diffs] == ["old", "old"]
