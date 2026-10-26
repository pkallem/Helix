from sqlalchemy import CheckConstraint
from sqlalchemy import Column
from sqlalchemy import Integer
from sqlalchemy import MetaData
from sqlalchemy import Table

from alembic.util import sqla_compat


def _table():
    names = ["zeta", "alpha", "mid", "beta", "omega", "gamma"]
    return Table("t", MetaData(), *[Column(n, Integer) for n in names])


def test_columns_in_order_of_occurrence():
    c = _table().c
    expr = c.zeta + c.alpha + c.mid + c.beta + c.omega + c.gamma
    found = sqla_compat._find_columns(expr)
    assert len(found) == 6
    assert [col.name for col in sqla_compat._find_columns(c.mid > c.beta)] == [
        "mid",
        "beta",
    ]
    assert found[0] is not found[1]


def test_each_column_once():
    c = _table().c
    found = sqla_compat._find_columns((c.beta > c.alpha) & (c.beta > c.zeta))
    assert [col.name for col in found] == ["beta", "alpha", "zeta"]


def test_check_constraint():
    t = _table()
    const = CheckConstraint(t.c.omega > t.c.beta)
    t.append_constraint(const)
    columns = sqla_compat._columns_for_constraint(const)
    assert [col.name for col in columns] == ["omega", "beta"]
