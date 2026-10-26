import pytest

import inflection


@pytest.fixture(autouse=True)
def restore():
    """The word lists are global."""
    saved = inflection.PLURALS[:], inflection.SINGULARS[:], set(inflection.UNCOUNTABLES)
    yield
    inflection.PLURALS[:], inflection.SINGULARS[:] = saved[:2]
    inflection.UNCOUNTABLES.clear()
    inflection.UNCOUNTABLES.update(saved[2])


def test_add_irregular():
    assert inflection.pluralize("die") == "dies"
    inflection.add_irregular("die", "dice")
    assert inflection.pluralize("die") == "dice"
    assert inflection.pluralize("Die") == "Dice"
    assert inflection.singularize("dice") == "die"
