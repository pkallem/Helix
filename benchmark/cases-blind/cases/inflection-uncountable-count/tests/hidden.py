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


def test_count_new_uncountable():
    assert inflection.count_noun(2, "firmware") == "2 firmwares"
    inflection.add_uncountable("firmware")
    assert inflection.count_noun(2, "firmware") == "2 firmware"
