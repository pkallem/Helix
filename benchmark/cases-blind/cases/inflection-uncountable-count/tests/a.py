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


def test_add_uncountable():
    assert inflection.pluralize("firmware") == "firmwares"
    inflection.add_uncountable("Firmware", "chess")
    assert inflection.pluralize("firmware") == "firmware"
    assert inflection.pluralize("Chess") == "Chess"
    assert inflection.singularize("chess") == "chess"
