import pytest

from apiary.schema import open_db
from apiary.breeding import ancestors
from apiary.hives import add_hive


@pytest.fixture
def db():
    return open_db()


def test_ancestors(db):
    oak = add_hive(db, "Oak", "orchard")
    twig = add_hive(db, "Twig", "orchard", split_from=oak)
    add_hive(db, "Leaf", "heath", split_from=twig)
    assert ancestors(db, "Leaf") == ["Twig", "Oak"]
    assert ancestors(db, "Oak") == []
