import random

import pytest

from helix.conflict.ranking import WEIGHTS, LearnedRanker, RuleRanker
from helix.core.models import Signal


def s(name, value=1.0):
    return Signal(name=name, value=value)


def test_noisy_or():
    r = RuleRanker()
    assert r.score([]) == 0
    assert r.score([s("value_changed")]) == pytest.approx(0.5)
    assert r.score([s("value_changed"), s("shared_test")]) == pytest.approx(1 - 0.5 * 0.7)
    # ten hits of one kind are one kind of evidence
    assert r.score([s("value_changed")] * 10) == pytest.approx(0.5)
    assert r.score([s("made_up")]) == 0
    with pytest.raises(ValueError):
        RuleRanker({"value_changed": 2})


def test_more_evidence_never_lowers_the_risk():
    rnd, r = random.Random(1), RuleRanker()
    for _ in range(200):
        signals = [s(rnd.choice(list(WEIGHTS)), rnd.random()) for _ in range(4)]
        assert r.score(signals) >= r.score(signals[:-1])


def test_learned_ranker_learns_which_signal_matters(tmp_path):
    rnd = random.Random(0)
    rows, labels = [], []
    for _ in range(80):
        y = rnd.random() < 0.5
        rows.append(([s("value_changed")] if y else []) + ([s("co_change")] if rnd.random() < 0.5 else []))
        labels.append(y)
    m = LearnedRanker().fit(rows, labels)
    assert m.score([s("value_changed")]) > 0.8 > 0.3 > m.score([s("co_change")])
    m.save(tmp_path / "m.json")
    assert LearnedRanker.load(tmp_path / "m.json").score([s("value_changed")]) == m.score([s("value_changed")])
    with pytest.raises(ValueError):
        LearnedRanker().fit(rows, [True] * len(rows))
