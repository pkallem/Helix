"""The lean client: what it says, how often, and that nothing is asked before it can be done."""

import pytest

from helix.bench.cases import git, load_cases
from helix.bench.conditions import VARIANTS
from helix.bench.scripted import scripted
from helix.sdk.testoutput import brief

FAILED = """..F.F.                                                                   [100%]
=================================== FAILURES ===================================
_________________________________ test_one _________________________________
tests/test_a.py:4: in test_one
    assert total() == 1.5
E   assert 150 == 1.5
_________________________________ test_two _________________________________
tests/test_a.py:9: in test_two
    assert total() == 1.5
E   assert 150 == 1.5
- generated xml file: /x/report.xml -
=========================== short test summary info ============================
FAILED tests/test_a.py::test_one - assert 150 == 1.5
FAILED tests/test_a.py::test_two - assert 150 == 1.5
2 failed, 4 passed in 0.12s
"""


def test_brief_says_every_different_failure_once():
    text = brief(FAILED, 2000)
    assert text.startswith("test_one, test_two (same error):") and text.endswith("2 failed, 4 passed in 0.12s")
    assert text.count("assert 150 == 1.5") == 1 and "generated xml" not in text and "[100%]" not in text


@pytest.mark.parametrize("output, wanted", [
    ("....    [100%]\n- generated xml file: /x -\n4 passed in 0.10s", "4 passed in 0.10s"),
    ("ERROR: file or directory not found: x.py\n\nno tests ran in 0.00s", "ERROR: file or directory not found: x.py\nno tests ran in 0.00s"),
    ("killed after 120 s", "killed after 120 s"),
])
def test_brief_without_failures(output, wanted):
    assert brief(output, 2000) == wanted


def test_brief_names_what_it_leaves_out():
    many = "\n".join(f"____ test_{i} ____\nt.py:{i}: in test_{i}\nE   error number {i} {'x' * 200}" for i in range(20))
    text = brief(f"{many}\n20 failed in 1.00s", 900)
    assert len(text) <= 1000 and "more different error(s)" in text and text.endswith("20 failed in 1.00s")


@pytest.fixture(scope="module")
def landed(tmp_path_factory):
    """Side a has landed while side b is at work, and b's edits depend on what a changed."""
    case = load_cases(ids=["shop-customer-lookup"])[0]
    c = VARIANTS["helix_lean"](case, tmp_path_factory.mktemp("lean").resolve(), None, make_agent=scripted(case))
    a, b = c.workers["a"], c.workers["b"]
    git(b.tree, "apply", "-", input=case.patch("b"))
    (b.tree / case.test_path("b")).write_text(case.test_source("b"))  # as if the agent had written it
    b.agent.say("x")
    first = [c.news(b), c.news(b)]
    git(a.tree, "apply", "-", input=case.patch("a"))
    a.agent.say("x")
    first.append(c.news(a))
    for _ in range(2):
        first.append(c.news(b))
    c.land(a)
    a.state = "landed"
    yield c, a, b, first
    c.close()


def test_before_the_merge_there_is_at_most_one_line(landed):
    c, a, b, first = landed
    told = [x for x in first if x]
    assert len(told) <= 2 and all("\n" not in x and "Go on with your task" in x for x in told)
    assert sum(r["how"] == "early" and r["side"] == "b" for r in c.reports) <= 1


def test_a_landed_change_is_merged_in_and_told_once(landed):
    c, a, b, _ = landed
    b.agent.messages.append({"role": "assistant", "content": []})
    assert c.news(b) == ""  # it has finished: the decision about its change says what is needed
    b.agent.say("x")
    text = c.news(b)
    assert "is now in your worktree" in text and "now raises CustomerNotFound" in text and "Rebase" not in text and len(text) <= 900
    assert git(b.tree, "merge-base", "--is-ancestor", "main", "HEAD", check=False).returncode == 0
    assert c.news(b) == ""
    assert [i["how"] for i in c.invalidations if i["side"] == "b"] == ["notice"]


def test_a_rejection_shows_the_failing_test_and_does_not_repeat_the_notice(landed):
    c, a, b, _ = landed
    tx = c.spaces["b"].manager.propose(c.tx["b"])
    assert tx.state.value == "needs_revision"
    text = c.sent_back(b, tx)
    assert text.startswith("Your change was not accepted.\nFailing tests") and "CustomerNotFound" in text
    assert "is now in your worktree" not in text


def test_only_the_lean_tool_and_the_products_client(landed):
    c, a, b, _ = landed
    assert list(b.agent.extra_tools) == ["lookup"] and "# What we know" not in b.agent.task
    assert all(ws.config.client.style == "lean" and ws.config.manager.clearing_rule == "always" for ws in c.spaces.values())
    fn = b.agent.extra_tools["lookup"][1]
    assert "shopkit/db.py" in fn({"what": "SCHEMA"}) and len(fn({"what": "SCHEMA"})) <= 700
    with pytest.raises(ValueError):
        fn({"what": " "})


def test_pass_mark_needs_every_run_and_all_three_parts():
    from helix.bench.report import LEAN_CASES, LEAN_SEEDS, pass_mark

    def rows(condition, tokens, bad=0):
        out = [{"case": c, "condition": condition, "seed": s, "invalid": "", "complete": True,
                "agents": {"a": {"usage": {"tokens": tokens, "usd": tokens / 1e6, "requests": 5}}}}
               for s in LEAN_SEEDS for group in LEAN_CASES.values() for c in group]
        for r in out[:bad]:
            r["complete"] = False
        return out

    base, good = rows("merge_queue", 100), rows("helix_lean", 109)
    assert len(base) == 48 and pass_mark(base + good)["passed"] is True
    assert pass_mark(base + good)["with_mcp_tool_list"]["ratio"]["tokens"] > 1.09
    assert pass_mark(base + good[1:])["passed"] is None and pass_mark([])["passed"] is None
    assert pass_mark(base + rows("helix_lean", 112))["passed"] is False
    assert pass_mark(base + rows("helix_lean", 1, bad=1))["passed"] is False
    with pytest.raises(SystemExit):
        pass_mark([*base, *good, {**good[0], "seed": 3}])


def test_a_share_charges_both_ledgers_and_stops_at_the_smaller_cap(tmp_path, monkeypatch):
    from helix.bench import budget

    monkeypatch.setitem(budget.SHARES, "lean", 0.10)
    whole = budget.Ledger(tmp_path / "ledger.json", 0.15)
    share = budget.Share("lean", whole)
    share.settle(share.reserve(0.08), 0.02)
    assert share.spent() == pytest.approx(0.02) and whole.spent() == pytest.approx(0.02)
    with pytest.raises(budget.BudgetExceeded):
        share.reserve(0.09)
    assert whole.spent() == pytest.approx(0.02)
    whole.reserve(0.10)  # somebody else
    with pytest.raises(budget.BudgetExceeded):
        share.reserve(0.05)
    assert budget.Share("lean", whole).spent() == pytest.approx(0.02)
