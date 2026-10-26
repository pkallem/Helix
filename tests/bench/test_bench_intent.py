"""The pilot of S1 without model calls: what models get to see, how their code is run, and the rule."""

import json

import pytest

from helix.bench import intent
from helix.bench.budget import BudgetExceeded, Ledger


@pytest.fixture(scope="module")
def cents(tmp_path_factory):
    """The merged reference patches of one development conflict."""
    [case] = intent.dev_cases(["shop-cents"])
    fact = {"pairs": [{"changed": "shopkit/pricing.py::order_total", "reader": ["shopkit/shipping.py::shipping_cost"], "writer": "a", "known": True}]}
    return case, intent.Materials(case, fact, tmp_path_factory.mktemp("m") / "repo")


def test_only_development_cases_are_opened():
    cases = intent.dev_cases()
    assert len(cases) == 44 and {c.split for c in cases} == {"dev", "dev2"}
    with pytest.raises(KeyError):
        intent.dev_cases(["no-such-case"])


def test_no_model_sees_tests_label_or_explanation(cents):
    case, m = cents
    for text in (m.both, *m.own.values()):
        assert case.why not in text and case.id not in text and "def test_" not in text and "tests/" not in text
    assert case.task_a in m.own["a"] and case.task_a not in m.own["b"]
    assert case.task_b in m.own["b"] and case.task_b not in m.own["a"]
    assert "shipping_cost" in m.both


OUTCOMES = '''
import enum
from decimal import Decimal
class E(enum.IntEnum):
    ONE = 1
def check_1(): return (1, [2.5, "x"], {"a": None}, E.ONE)
def check_2(): return undefined
def check_3(): return Decimal("1")
def check_4():
    from shopkit.config import load
    return load({"SHOP_SESSION_TTL": "soon"}).session_ttl
def check_5():
    import time
    return time.perf_counter()
'''


def test_faults_of_the_probe_and_of_the_program_are_told_apart(cents):
    _, m = cents
    good, bad = intent.observe(m.repo, m.shas["base"], OUTCOMES, "check_")
    assert good["check_1"] == {"value": [1, [2.5, "x"], {"a": None}, 1]}
    assert good["check_4"]["error"] == "ValueError"  # raised inside the program: a result
    assert set(good) == {"check_1", "check_4"} and len(bad) == 3
    assert intent.observe(m.repo, m.shas["base"], "import nothing_like_it\ndef check_1(): return 1", "check_")[0] == {}
    assert intent.observe(m.repo, m.shas["base"], "def check_1(: pass", "check_")[0] == {}


def test_failed_assertions_count_and_broken_tests_do_not(cents):
    _, m = cents
    code = "import pytest\ndef test_1(): assert 1 == 2\ndef test_2(): assert True\ndef test_3(): {}['x']\ndef test_4():\n    with pytest.raises(ValueError): pass\n"
    good, bad = intent.observe(m.repo, m.shas["base"], code, "test_")
    assert {n for n, o in good.items() if "error" in o} == {"test_1", "test_4"} and "test_2" in good and len(bad) == 1


@pytest.mark.parametrize(("a", "b", "expected"), [
    ({"value": 5}, {"value": 5.0}, "agree"), ({"value": 4}, {"value": 4}, "both against"), ({"value": 5}, {"value": 4}, "disagree"),
    (None, {"value": 4}, "one against"), ({"value": 5}, None, "agree"), (None, None, "undetermined"), ({"error": "KeyError"}, {"value": 5}, "disagree")])
def test_the_rule(a, b, expected):
    assert intent.settle({"value": 5}, a, b) == expected


def test_expected_exceptions_may_name_a_base_class():
    raised = {"error": "PeriodClosed", "kinds": ["PeriodClosed", "LedgerError", "Exception"]}
    assert intent.settle(raised, {"error": "LedgerError"}, None) == "agree"
    assert intent.settle(raised, {"error": "KeyError"}, None) == "one against"
    assert not intent.equal(True, 1) and intent.equal([0.1 + 0.2], [0.3])


def test_a_whole_run_of_s1_with_scripted_answers(cents):
    _, m = cents
    seen = []

    def ask(system, text, schema):
        seen.append((system, text))
        if system == intent.PROBER:
            broken = len(seen) == 1
            return {"idea": "", "code": "def check_1(): return nothing" if broken else "def check_1(): return 1 + 1"}
        mine = "3" if "<your_task>" in text else "?"
        return {"answers": [{"function": "check_1()", "reasoning": "", "determined": True, "outcome": "value", "value_json": mine, "exception_type": ""}]}

    r = intent.arm_s1(ask, m)
    assert r["outcome"] == "both against" and r["flag"] and r["probe"]["attempts"] == 2
    assert "<problems>" in seen[1][1] and len(seen) == 4
    for system, text in seen[2:]:
        assert system == intent.AUTHOR and '"value": 2' not in text and "suspicion" not in text and "<task_of" not in text
    json.dumps(r)


def test_no_answer_is_an_invalid_run_and_flags_nothing(cents):
    _, m = cents
    for arm in intent.ARMS.values():
        r = arm(lambda *_: None, m)
        assert r["outcome"] == "invalid" and r["flag"] is False


def test_measures():
    def row(case, label, flag):
        return {"case": case, "label": label, "flag": flag, "repo": case, "usage": {"usd": 1.0, "tokens": 10}}

    rows = [row("c1", "conflict", True), row("c2", "conflict", False), row("k1", "control", False), row("k2", "control", False)]
    assert intent.balanced(rows) == 0.75
    more = [row("c1", "conflict", False), row("c1", "conflict", False), row("c2", "conflict", True), row("c2", "conflict", True)]
    assert [r["flag"] for r in intent.voted(rows[:2], more, 3)] == [False, True]


def test_the_pilot_cap_refuses(tmp_path):
    ledger = Ledger(tmp_path / "l.json", cap=0.001)
    with pytest.raises(BudgetExceeded):
        ledger.reserve(0.002)
