"""The parts that must not go wrong: the spending cap, the key, the agent's confinement, and grading."""

import json
import threading
from types import SimpleNamespace as NS

import pytest

from helix.bench import agent as A
from helix.bench import budget, live
from helix.bench.cases import commit_all, git, load_cases
from helix.bench.conditions import CONDITIONS, head_of
from helix.bench.runner import commit_box, pytest_in, suite
from helix.bench.scripted import scripted


def ledger(tmp_path, cap=1.0):
    return budget.Ledger(tmp_path / "ledger.json", cap)


def test_cap_holds_under_concurrency_and_restarts(tmp_path):
    refused = []

    def spend():
        for _ in range(10):
            try:
                ledger(tmp_path, 0.5).reserve(0.02)
            except budget.BudgetExceeded:
                refused.append(1)

    threads = [threading.Thread(target=spend) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert ledger(tmp_path).spent() <= 0.5 + 1e-9
    assert len(refused) == 25
    assert budget.Ledger(tmp_path / "x.json", 100).cap == budget.CAP_USD == 4.00


def test_settling_replaces_the_reservation(tmp_path):
    led = ledger(tmp_path)
    rid = led.reserve(0.4)
    led.settle(rid, 0.01)
    assert led.spent() == pytest.approx(0.01)


def test_costs():
    usage = {"input": 1000, "write": 2000, "read": 10_000, "output": 500}
    assert budget.actual("claude-haiku-5-5", usage) == pytest.approx((100 + 250 + 100 + 250) / 1e6)
    assert budget.actual("claude-haiku-5-5", {**usage, "read": 200_000}) == pytest.approx((500 + 1250 + 10_000 + 1250) / 1e6)
    assert budget.worst_case("claude-haiku-5-5", 13_500, 500) >= budget.actual("claude-haiku-5-5", usage)


def test_key_sources(tmp_path, monkeypatch):
    f = tmp_path / "env"
    f.write_text("OTHER=1\nexport ANTHROPIC_API_KEY='from-file'\n")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("HELIX_KEY_FILE", raising=False)
    with pytest.raises(RuntimeError):
        budget.load_key()
    monkeypatch.setenv("HELIX_KEY_FILE", str(f))
    assert budget.load_key() == "from-file"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert budget.load_key() == "from-env"


def make(tmp_path, **kw):
    tree = tmp_path / "tree"
    tree.mkdir(exist_ok=True)
    (tree / "a.py").write_text("x = 1\n")
    return A.Agent("t", tree, ledger(tmp_path), "do it", **kw)


@pytest.mark.parametrize("path", ["../out.py", "/etc/passwd", ".git/config", ".", "link/x"])
def test_files_outside_the_tree_are_refused(tmp_path, path):
    a = make(tmp_path)
    (tmp_path / "tree" / "link").symlink_to(tmp_path)
    for tool, args in (("read_file", {}), ("write_file", {"content": "x"}), ("delete_file", {})):
        text, bad = a._call(tool, {"path": path, **args})
        assert bad, text
    assert not (tmp_path / "out.py").exists()


def test_tools(tmp_path):
    a = make(tmp_path)
    assert a._call("edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 2"}) == ("edited", False)
    assert a._call("edit_file", {"path": "a.py", "old": "nope", "new": ""})[1]
    assert a._call("search", {"text": "x = 2"})[0] == "a.py:1: x = 2"
    assert a._call("run_tests", {"paths": ["--co"]})[1]
    assert a._call("shell", {"cmd": "ls"})[1]
    assert a._call("read_file", {"path": 3})[1]


def reply(*content, stop="end_turn"):
    return NS(content=list(content), stop_reason=stop, usage=NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0,
                                                                 cache_creation_input_tokens=0))


def test_loop_appends_only_and_passes_news(tmp_path, monkeypatch):
    news = iter(["", "somebody changed x"])
    a = make(tmp_path, news=lambda: next(news, ""))
    sent = []
    answers = iter([reply(NS(type="tool_use", id="1", name="read_file", input={"path": "a.py"}), stop="tool_use"),
                    reply(NS(type="text", text="done")), reply(NS(type="text", text="really done"))])

    def create(**params):
        sent.append([json.dumps(m, default=str) for m in params["messages"]])
        return next(answers)

    monkeypatch.setattr(A, "client", lambda: NS(messages=NS(create=create)))
    a.work()
    assert len(sent) == 3
    assert all(later[: len(earlier)] == earlier for earlier, later in zip(sent, sent[1:]))
    assert "somebody changed x" in sent[2][-1]
    assert a.usage.requests == 3 and a.ledger.spent() == pytest.approx(3 * 3.5e-6)


def test_no_request_leaves_when_the_cap_is_reached(tmp_path, monkeypatch):
    a = make(tmp_path)
    a.ledger = ledger(tmp_path, 0.001)
    monkeypatch.setattr(A, "client", lambda: pytest.fail("a request was sent"))
    with pytest.raises(budget.BudgetExceeded):
        a.work()


@pytest.mark.parametrize("name, ok", [("independent", False), ("merge_queue", True)])
def test_scripted_condition_on_a_conflict(tmp_path, name, ok):
    case = load_cases(ids=["shop-customer-lookup"])[0]
    c = CONDITIONS[name](case, tmp_path, None, make_agent=scripted(case))
    c.run()
    assert not c.broken
    graded = live.judge(case, c.repo, head_of(c.repo), case.graders)
    assert graded["suite"]["ok"]
    assert all(r["ok"] for r in graded.values()) is ok


@pytest.mark.parametrize("tests", [True, False])
def test_gap_between_the_tests_a_team_has_and_the_graders(tmp_path, tests):
    case = load_cases(ids=["shop-customer-lookup"])[0]
    c = CONDITIONS["independent"](case, tmp_path, None, make_agent=scripted(case, tests=tests))
    c.run()
    solo = {s: live.judge(case, c.repo, w.solo, (s,), suite=False)[s] for s, w in c.workers.items()}
    gap = live.test_gap(case, c, solo)
    assert gap["arose"] is True
    assert gap["caught"] is tests


def test_code_written_by_an_agent_cannot_read_the_graders(tmp_path):
    case = load_cases(ids=["shop-customer-lookup"])[0]
    a = make(tmp_path)
    targets = [str(case.dir / "tests" / "b.py"), str(case.dir / "case.json"), str(case.dir)]
    (tmp_path / "tree" / "test_peek.py").write_text(f"""
import os, pytest
@pytest.mark.parametrize("p", {targets!r})
def test_peek(p):
    with pytest.raises(OSError):
        os.listdir(p) if os.path.isdir(p) else open(p).read()
def test_control():
    assert open(__file__).read()
""")
    text, bad = a._call("run_tests", {})
    assert not bad and "4 passed" in text, text


def test_gap_sees_a_conflict_that_only_a_hidden_test_exposes(tmp_path):
    case = load_cases("dev2", ["ledger-filed-periods"])[0]
    c = CONDITIONS["independent"](case, tmp_path, None, make_agent=scripted(case))
    c.run()
    solo = {s: live.judge(case, c.repo, w.solo, (s,), suite=False)[s] for s, w in c.workers.items()}
    gap = live.test_gap(case, c, solo)
    assert gap["arose"] is True and all("hidden" in t for t in gap["broken"])
    assert gap["caught"] is False


def test_blanket_condition_asks_only_the_second_agent(tmp_path):
    case = load_cases(ids=["shop-customer-lookup"])[0]
    c = CONDITIONS["merge_queue_tests"](case, tmp_path, None, make_agent=scripted(case))
    c.run()
    assert not c.broken and len(c.requests) == 1
    assert c.workers[c.requests[0]["side"]].rounds >= 1


def test_what_a_requested_test_was_worth(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    before = commit_all(repo, "before")
    (repo / "m.py").write_text("def f():\n    return 2\n")
    (repo / "test_m.py").write_text("from m import f\n\ndef test_f():\n    assert f() == 2\n")
    after = commit_all(repo, "test and repair")
    got = live.outcome_of_request(repo, {"side": "a", "before": before, "after": after}, alone=after)
    assert (got["tests_added"], got["found"], got["passes_alone"]) == (1, True, True)
    assert live.outcome_of_request(repo, {"side": "a", "before": before, "after": after}, alone=before)["passes_alone"] is False
    assert live.outcome_of_request(repo, {"side": "a", "before": after, "after": after})["tests_added"] == 0


def test_the_gate_runs_new_test_files_that_a_plain_run_does_not_collect(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "pytest.ini").write_text("[pytest]\ntestpaths = test_old.py\n")
    (repo / "test_old.py").write_text("def test_old():\n    pass\n")
    base = commit_all(repo, "base")
    (repo / "test_new.py").write_text("class TestNew:\n    def test_new(self):\n        assert False\n")
    commit = commit_all(repo, "a test that a plain run ignores")
    with commit_box(repo, commit) as box:
        assert pytest_in(box).ok
    got = suite(repo, base, commit)
    assert not got.ok and len(got.outcomes) == 2 and "test_new" in got.tail
    (repo / "pytest.ini").write_text("[pytest]\n")
    once = suite(repo, base, commit_all(repo, "collected now"))
    assert not once.ok and len(once.outcomes) == 2
