import pytest

import more_itertools as mi


def test_first_row():
    prices = [30, 10, 20]
    names = ['pear', 'apple', 'plum']
    assert mi.first_together([prices, names]) == (10, 'apple')
    assert mi.first_together([prices, names], reverse=True) == (30, 'pear')
    assert mi.first_together([prices, names], key_list=(1,)) == (10, 'apple')


def test_falsy_items():
    assert mi.first_together([[0, 1], ['', 'x']]) == (0, '')


def test_default():
    assert mi.first_together([[], []], default=None) is None
    assert mi.first_together([[1, 2], []], default='none') == 'none'


def test_empty_without_default():
    with pytest.raises(ValueError):
        mi.first_together([[], []])
