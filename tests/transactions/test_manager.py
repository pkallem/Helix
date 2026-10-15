import json
import random
import subprocess
import sys
import threading
from dataclasses import replace

import pytest
from shopfiles import FILES, write

from helix.core.models import (
    Assumption,
    AssumptionKind,
    Contract,
    Event,
    ReadEntry,
    ScheduledTask,
    SchedulePlan,
    Source,
    Transaction,
    TxState,
    VerificationReport,
    WriteEntry,
)
from helix.transactions.gitops import TRAILER
from helix.transactions.states import TERMINAL, TRANSITIONS, DirtyWorktree, IllegalTransition, Validation
from helix.workspace import Workspace, WorkspaceConfig


S = TxState
PRICING = FILES["shop/pricing.py"]
# A makes the currency mandatory and fixes every caller there is. B adds a caller of the old form.
A = {"shop/pricing.py": PRICING.replace("def total(net, qty=1):", "def total(net, qty, currency):")
     .replace("{total(net)}", "{total(net, 1, 'EUR')}"),
     "tests/test_pricing.py": FILES["tests/test_pricing.py"].replace("total(2, 3)", "total(2, 3, 'EUR')")}
B = {"shop/orders.py": "from shop.pricing import total\n\n\ndef place(items):\n    return total(len(items), 5)\n",
     "tests/test_orders.py": "from shop.orders import place\n\n\ndef test_place():\n    assert place([1, 2]) == 10\n"}
B_FIXED = {"shop/orders.py": B["shop/orders.py"].replace("5)", "5, 'EUR')")}


def start(ws, name, files=None, **kw):
    tx = ws.manager.register(name, f"Work of {name}", **kw)
    if files:
        write(ws.root / ".helix-state" / "worktrees" / tx.id, files)
    return tx


def edit(tx, files):
    from pathlib import Path

    write(Path(tx.worktree), files)


def trunk_file(ws, path):
    return ws.git.show("main", path).decode()


def test_headline(ws):
    """Merges cleanly, passes alone, fails together: detected, told to the right agent, revised, verified."""
    m = ws.manager
    a, b = start(ws, "alice", A), start(ws, "bob", B)
    m.observe(a.id)
    m.observe(b.id)

    a = m.propose(a.id)
    assert (a.state, a.evidence) == (S.APPROVED, "tested"), a.decision_reason
    b1 = m.propose(b.id)  # alice is approved and not on the trunk yet: nothing bob could adapt to
    assert b1.state == S.DEFERRED and a.id in b1.decision_reason
    pair = [r for r in ws.store.all(VerificationReport) if set(r.tx_ids) == {a.id, b.id}]
    assert pair[-1].verdict == "verified_regression" and "tests/test_orders.py::test_place" in pair[-1].regressions

    assert m.commit(a.id).state == S.COMMITTED
    assert "currency" in trunk_file(ws, "shop/pricing.py")
    b2 = m.get(b.id)
    assert b2.state == S.NEEDS_REVISION
    [note] = [n for n in m.notifications(b.id) if n.severity == "critical" and "was committed" in n.message]
    assert "total" in note.message and "currency" in note.message and a.id in note.message and note.action
    assert not [n for n in m.notifications(a.id) if n.severity == "critical"]

    b3 = m.rebase(b.id)
    assert b3.state == S.ACTIVE and b3.base_commit == ws.git.resolve("main")
    again = m.propose(b.id)  # rebased and not adapted
    assert again.state == S.NEEDS_REVISION
    edit(b3, B_FIXED)
    done = m.propose(b.id)
    assert (done.state, done.evidence) == (S.APPROVED, "tested"), done.decision_reason
    assert m.commit(b.id).state == S.COMMITTED
    assert [c.subject for c in ws.git.log(limit=2)] == ["Work of bob", "Work of alice"]
    assert (ws.root / "shop/orders.py").read_text() == B_FIXED["shop/orders.py"]  # clean checkout follows
    assert ws.git.run("status", "--porcelain") == ""
    assert all(c.status.value == "resolved" for c in m.conflicts())


def test_additive_change_disturbs_nobody(ws):
    m = ws.manager
    a = start(ws, "a", {"shop/pricing.py": PRICING.replace("qty=1", "qty=1, currency='EUR'") + "\n\ndef extra():\n    return 1\n"})
    b = start(ws, "b", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    m.observe(b.id)
    assert m.propose(a.id).state == S.APPROVED
    m.commit(a.id)
    assert m.get(b.id).state == S.ACTIVE
    assert m.notifications(b.id) == [] and m.conflicts(b.id) == []
    assert m.propose(b.id).state == S.APPROVED
    assert m.commit(b.id).state == S.COMMITTED


def test_unchanged_conflict_notifies_once(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.propose(a.id, verify=False)
    m.commit(a.id)
    before = len(m.notifications(b.id, unacknowledged_only=False))
    for n in m.notifications(b.id):
        m.acknowledge(n.id)
    for _ in range(3):
        m.observe(b.id)
        assert m.propose(b.id, verify=False).state == S.NEEDS_REVISION
    assert len(m.notifications(b.id, unacknowledged_only=False)) == max(before, 1)
    assert m.get(b.id).revision <= 1


def test_trunk_moves_between_propose_and_commit(ws):
    m = ws.manager
    b = start(ws, "b", B)
    assert m.propose(b.id).state == S.APPROVED
    write(ws.root, A)  # a person commits with plain git
    ws.git.run("commit", "-qam", "by hand")
    head = ws.git.head()
    out = m.commit(b.id)
    assert out.state == S.NEEDS_REVISION and ws.git.head() == head

    c = start(ws, "c", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    assert m.propose(c.id).state == S.APPROVED
    write(ws.root, {"NOTES.md": "x\n"})
    ws.git.run("add", "-A")
    ws.git.run("commit", "-qm", "notes")
    first = ws.store.get(Validation, c.id).report_id
    assert m.commit(c.id).state == S.COMMITTED  # validated again, against the new trunk
    assert ws.store.get(Validation, c.id).report_id != first


def test_tested_tree_is_the_published_tree(ws, monkeypatch):
    """Editing the worktree while the tests run must neither help nor hurt."""
    m = ws.manager
    bad = {"shop/stock.py": "def count(sku):\n    return 99\n"}
    good = {"shop/stock.py": FILES["shop/stock.py"]}
    tx = start(ws, "a", bad)
    real = ws.verifier._verify

    def meddle(*a, **kw):
        edit(tx, good)
        try:
            return real(*a, **kw)
        finally:
            edit(tx, bad)

    against = ws.verifier.verify_against

    def verify_against(*a, **kw):
        edit(tx, good)  # before the verifier looks at anything
        return against(*a, **kw)

    monkeypatch.setattr(ws.verifier, "_verify", meddle)
    monkeypatch.setattr(ws.verifier, "verify_against", verify_against)
    out = m.propose(tx.id)
    assert out.state == S.NEEDS_REVISION, out.decision_reason
    report = ws.store.get(VerificationReport, ws.store.get(Validation, tx.id).report_id)
    assert report.subject_commits[tx.id] == ws.store.get(Validation, tx.id).tx_head
    with pytest.raises(IllegalTransition):
        m.commit(tx.id)


def test_commit_publishes_the_approved_tree_or_nothing(ws):
    m = ws.manager
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    m.propose(tx.id)
    rec = ws.store.get(Validation, tx.id)
    report = ws.store.get(VerificationReport, rec.report_id)
    assert rec.tree == report.combined_tree
    # an approval that names another tree is not trusted: validated again first
    ws.store.put(rec.model_copy(update={"tree": "0" * 40}))
    assert m.commit(tx.id).state == S.COMMITTED
    assert ws.git.run("rev-parse", "main^{tree}").strip() == report.combined_tree
    assert ws.store.get(Validation, tx.id).report_id != rec.report_id


def test_edit_after_approval_needs_a_new_proposal(ws):
    m, head = ws.manager, ws.git.head()
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    m.propose(tx.id)
    edit(tx, {"shop/sneaky.py": "x = 1\n"})
    with pytest.raises(ValueError, match="changed after it was approved"):
        m.commit(tx.id)
    assert m.get(tx.id).state == S.ACTIVE and ws.git.head() == head and m.get(tx.id).evidence == ""


def test_edited_approval_can_be_proposed_again(ws):
    m = ws.manager
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    first = m.propose(tx.id)
    report = ws.store.get(Validation, tx.id).report_id
    assert m.observe(tx.id).state == S.APPROVED and m.propose(tx.id).state == S.APPROVED
    assert ws.store.get(Validation, tx.id).report_id == report and first.evidence == "tested"  # kept, not redone

    edit(tx, {"shop/stock.py": "def count(sku):\n    return 99\n"})
    out = m.observe(tx.id)
    assert (out.state, out.evidence) == (S.ACTIVE, "")
    assert m.propose(tx.id).state == S.NEEDS_REVISION
    edit(tx, {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    assert m.propose(tx.id).state == S.APPROVED
    edit(tx, {"shop/more.py": "x = 1\n"})  # proposing without observing first works too
    out = m.propose(tx.id)
    assert out.state == S.APPROVED and ws.store.get(Validation, tx.id).report_id != report
    assert "shop/more.py" in ws.git.ls_tree(out.head_commit)


def test_withdrawn_approval_releases_whoever_waited(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.propose(a.id)
    assert m.propose(b.id).state == S.DEFERRED
    edit(a, {"shop/more.py": "x = 1\n"})
    m.observe(a.id)
    assert m.get(b.id).state == S.ACTIVE


def test_certain_conflicts_are_critical_and_suspicions_are_not(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.observe(b.id)
    assert [n.severity for n in m.notifications(b.id)] == ["critical"]  # both still working
    assert m.notifications(a.id) == []
    c = start(ws, "c", {"shop/stock.py": "def count(sku):\n    return 1\n"})
    d = start(ws, "d", {"shop/stock.py": "def count(sku):\n    return 2\n"})
    m.observe(d.id)
    assert {n.severity for t in (c, d) for n in m.notifications(t.id)} == {"warning"}


def test_evidence_and_required_tests(ws):
    m = ws.manager
    doc = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    out = m.propose(doc.id, verify=False)
    assert (out.state, out.evidence) == (S.APPROVED, "untested")
    write(ws.root, {".helix.yml": "require_tests: true\n"})
    ws.git.run("add", "-A")
    ws.git.run("commit", "-qm", "policy")
    with pytest.raises(ValueError, match="require_tests"):
        m.commit(doc.id)
    out = m.propose(doc.id)
    assert (out.state, out.evidence) == (S.APPROVED, "tested")
    assert m.commit(doc.id).evidence == "tested"
    # a transaction cannot switch the rule off for itself
    own = start(ws, "b", {".helix.yml": "require_tests: false\n"})
    assert m.propose(own.id, verify=False).state == S.NEEDS_REVISION


def test_dirty_main_worktree_is_left_alone(ws):
    m, head = ws.manager, ws.git.head()
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    m.propose(tx.id)
    write(ws.root, {"shop/orders.py": "mine = 1\n"})
    with pytest.raises(DirtyWorktree):
        m.commit(tx.id)
    assert ws.git.head() == head and (ws.root / "shop/orders.py").read_text() == "mine = 1\n"
    assert m.get(tx.id).state == S.APPROVED
    # another branch is not checked out anywhere, so it can take the change
    ws.git.run("branch", "next")
    assert m.commit(tx.id, target_branch="next").state == S.COMMITTED
    assert ws.git.head() == head and ws.git.resolve("next") != head
    assert (ws.root / "shop/orders.py").read_text() == "mine = 1\n"


def test_untracked_file_in_the_way(ws):
    m, head = ws.manager, ws.git.head()
    tx = start(ws, "a", {"shop/new.py": "x = 1\n"})
    m.propose(tx.id)
    write(ws.root, {"shop/new.py": "precious\n"})
    with pytest.raises(Exception, match="overwritten"):
        m.commit(tx.id)
    assert ws.git.head() == head and (ws.root / "shop/new.py").read_text() == "precious\n"
    assert m.get(tx.id).state == S.APPROVED


RACER = """
import sys, json
from helix.workspace import Workspace
ws = Workspace(sys.argv[1])
sys.stdin.readline()
try:
    tx = ws.manager.commit(sys.argv[2])
except ValueError:  # the other commit already sent this one back for revision
    tx = ws.manager.get(sys.argv[2])
print(json.dumps([tx.state.value, tx.decision_reason]))
"""


@pytest.mark.parametrize("other,states", [
    ({"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"}, ["committed", "committed"]),
    (B, ["committed", "needs_revision"]),
])
def test_two_processes_race_to_commit(ws, other, states):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", other)
    # approve both against the same trunk, as two concurrent proposals would
    for t in (a, b):
        m._detect_peers = lambda *x, **k: {}
        assert m.propose(t.id).state == S.APPROVED
    base = ws.git.head()
    ps = [subprocess.Popen([sys.executable, "-c", RACER, str(ws.root), t.id], stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for t in (a, b)]
    for p in ps:
        p.stdin.write("go\n")
        p.stdin.flush()
    out = [p.communicate(timeout=100) for p in ps]
    got = [json.loads(o)[0] if o else e for o, e in out]
    assert sorted(got) == states, out
    log = ws.git.log("main")
    landed = states.count("committed")
    assert log[landed].sha == base  # linear, nothing lost
    assert ws.git.run("status", "--porcelain") == ""


def test_abort_cleans_up_and_releases(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.propose(a.id)
    assert m.propose(b.id).state == S.DEFERRED
    edit(a, {"scratch.txt": "uncommitted"})
    out = m.abort(a.id, "not needed")
    assert out.state == S.ABORTED and out.worktree is None
    assert not (ws.root / ".helix-state/worktrees" / a.id).exists()
    assert a.id not in ws.git.run("worktree", "list") and "rg/" + a.id not in ws.git.run("branch")
    assert m.get(b.id).state == S.ACTIVE
    assert m.propose(b.id).state == S.APPROVED
    with pytest.raises(IllegalTransition):
        m.abort(a.id)


def test_abort_during_validation_wins(ws, monkeypatch):
    m = ws.manager
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    real = ws.verifier.verify_against

    def slow(*a, **kw):
        t = threading.Thread(target=m.abort, args=(tx.id,))
        t.start()
        t.join()
        return real(*a, **kw)

    monkeypatch.setattr(ws.verifier, "verify_against", slow)
    assert m.propose(tx.id).state == S.ABORTED


def test_prerequisites(ws):
    m = ws.manager
    a = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    b = start(ws, "b", {"shop/x.py": "x = 1\n"}, depends_on=[a.id])
    assert m.propose(b.id, verify=False).state == S.DEFERRED
    m.propose(a.id, verify=False)
    m.commit(a.id)
    assert m.get(b.id).state == S.ACTIVE
    assert m.propose(b.id, verify=False).state == S.APPROVED
    c = start(ws, "c", {"shop/y.py": "y = 1\n"}, depends_on=[b.id])
    m.abort(b.id)
    assert m.propose(c.id, verify=False).state == S.ESCALATED
    assert m.reopen(c.id, "go on without it").state == S.ACTIVE
    with pytest.raises(KeyError):
        m.register("d", "d", depends_on=["tx_nope"])


def test_escalates_after_repeated_failed_revisions(ws):
    m = ws.manager
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return 0\n"})
    states = []
    for i in range(4):
        edit(tx, {"shop/stock.py": f"def count(sku):\n    return {i + 50}\n"})
        states.append(m.propose(tx.id).state)
    assert states == [S.NEEDS_REVISION] * 3 + [S.ESCALATED]
    with pytest.raises(IllegalTransition):
        m.propose(tx.id)
    edit(tx, {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    m.reopen(tx.id, "the test is right")
    assert m.propose(tx.id).state == S.APPROVED


def test_rebase_with_overlapping_edits(ws):
    m = ws.manager
    a = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    b = start(ws, "b", {"shop/stock.py": "def count(sku):\n    return 0 + len(sku)\n"})
    m.propose(a.id)
    m.commit(a.id)
    assert m.propose(b.id).state == S.NEEDS_REVISION
    assert "stock.py" in m.get(b.id).decision_reason
    out = m.rebase(b.id)
    assert out.state == S.NEEDS_REVISION and "<<<<<<<" in (ws.root / ".helix-state/worktrees" / b.id / "shop/stock.py").read_text()
    assert m.propose(b.id).state == S.NEEDS_REVISION  # markers still there
    with pytest.raises(ValueError):
        m.rebase(b.id)
    assert ws.git.run("for-each-ref", f"refs/helix/backup/{b.id}/")
    edit(b, {"shop/stock.py": "def count(sku):\n    return 0 + len(sku) + 0\n"})
    assert m.propose(b.id).state == S.APPROVED
    assert m.commit(b.id).state == S.COMMITTED


def test_merge_drivers_never_run(ws, tmp_path):
    """A driver in the user's config, selected by .gitattributes, would run unsandboxed on agent content."""
    m, ran = ws.manager, tmp_path / "ran"
    ws.git.run("config", "merge.evil.driver", f"touch '{ran}'; cp %B %A")
    write(ws.root, {".gitattributes": "*.py merge=evil\n",
                    "shop/stock.py": "def count(sku):\n    return len(sku)\n\n\ndef a():\n    return 1\n\n\ndef b():\n    return 1\n"})
    ws.git.run("add", "-A")
    ws.git.run("commit", "-qm", "attributes")
    text = (ws.root / "shop/stock.py").read_text()
    a = start(ws, "a", {"shop/stock.py": text.replace("return len(sku)", "return len(sku) + 0")})
    b = start(ws, "b", {"shop/stock.py": text + "\n\ndef c():\n    return 1\n"})
    c = start(ws, "c", {"shop/stock.py": text + "\n\ndef d():\n    return 1\n"})
    m.propose(a.id)
    assert m.commit(a.id).state == S.COMMITTED
    assert m.propose(b.id).state == S.APPROVED  # both sides changed the file, so a merge really happens
    assert m.commit(b.id).state == S.COMMITTED
    assert "+ 0" in trunk_file(ws, "shop/stock.py") and "def c" in trunk_file(ws, "shop/stock.py")
    assert m.rebase(c.id).state == S.NEEDS_REVISION
    assert not ran.exists()


def test_unconfirmed_static_break_is_not_approved(ws):
    """No test reaches the broken call, so the run alone would look fine."""
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", {"shop/orders.py": B["shop/orders.py"]})
    m.propose(a.id)
    m.commit(a.id)
    out = m.propose(b.id)
    assert out.state == S.NEEDS_REVISION and "total" in out.decision_reason
    ws.detector.config = WorkspaceConfig.ablate("semantic_graph").detector  # the verifier's finding must be enough
    out = m.propose(b.id)
    assert out.state == S.NEEDS_REVISION, out.decision_reason


PLAN = [WriteEntry(symbol_id="shop/pricing.py::total")]


def test_a_shared_plan_is_told_to_one_side_only(ws):
    m = ws.manager
    a, b = start(ws, "a", intended_writes=PLAN), start(ws, "b", intended_writes=PLAN)
    assert m.notifications(a.id) == []  # it goes first; there is nothing for it to do
    [n] = m.notifications(b.id)
    assert a.id in n.message and "no code yet" in n.message and "until 'Work of a'" in n.action
    m.adopt(ws.scheduler.plan([m.get(a.id), m.get(b.id)], policy="sequential"))
    assert m.notifications(a.id) == []
    [n] = m.notifications(b.id)
    assert "scheduled before you" in n.message and "the schedule puts it first" in n.action


def test_an_adopted_schedule_decides_who_is_told(ws):
    m = ws.manager
    a, b = start(ws, "a", intended_writes=PLAN), start(ws, "b", intended_writes=PLAN)
    m.adopt(SchedulePlan(tasks=[ScheduledTask(tx_id=b.id, wave=0, mode="optimistic"),
                                ScheduledTask(tx_id=a.id, wave=1, mode="sequenced", wait_for=[b.id])]))
    assert m.notifications(b.id) == [] and len(m.notifications(a.id)) == 1


def test_a_notice_carries_change_contract_and_step(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.observe(b.id)
    [n] = m.notifications(b.id)
    assert "still being written" in n.message and "New contract: `total(net, qty, currency)`" in n.message
    assert "-def total(net, qty=1):" in n.message and "+def total(net, qty, currency):" in n.message
    assert n.action.startswith("Go on with the parts that do not depend on") and "shop/orders.py:5" in n.action
    m.propose(a.id)
    assert m.propose(b.id).state == S.DEFERRED
    [again] = m.notifications(b.id)  # the same notice, brought up to date
    assert again.id == n.id and "about to land" in again.message and again.action.startswith("Wait until 'Work of a'")
    m.commit(a.id)
    [n] = m.notifications(b.id)  # the earlier, unread one is out of date and gone
    assert "was committed as" in n.message and n.action.startswith("Rebase, then change the call at shop/orders.py:5")


def test_the_writer_is_told_when_the_reader_lands_first(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    assert m.propose(b.id).state == S.APPROVED
    [n] = m.notifications(a.id)
    assert "update `shop/orders.py::place` to your new `shop/pricing.py::total`" in n.action
    assert m.notifications(b.id) == []


def test_failure_after_a_rebase_is_attributed_to_the_interaction(ws):
    """No interface changes, so only running the tests shows it, and after the rebase 'alone' means combined."""
    m = ws.manager
    a = start(ws, "a", {"shop/stock.py": "def count(sku):\n    if not sku:\n        return None\n    return len(sku)\n"})
    b = start(ws, "b", {"shop/report.py": "from shop.stock import count\n\n\ndef line():\n    return count('') + 1\n",
                        "tests/test_report.py": "from shop.report import line\n\n\ndef test_line():\n    assert line() == 1\n"})
    m.propose(a.id)
    assert m.propose(b.id).state == S.DEFERRED
    m.commit(a.id)
    m.rebase(b.id)
    out = m.propose(b.id)
    assert out.state == S.NEEDS_REVISION
    assert "on its own" not in out.decision_reason and "count" in out.decision_reason
    assert "tests/test_report.py::test_line pass separately and fail with both" in out.decision_reason
    notes = " ".join(n.message + n.action for n in m.notifications(b.id))
    assert "fails on its own" not in notes and "Work of a" in notes

    # a failure of its own is still called that, next to the interaction
    edit(b, {"tests/test_own.py": "def test_own():\n    assert False\n"})
    out = m.propose(b.id)
    assert "it fails on its own: tests/test_own.py::test_own" in out.decision_reason
    edit(b, {"tests/test_own.py": "", "shop/report.py": "from shop.stock import count\n\n\ndef line():\n    return (count('') or 0) + 1\n"})
    assert m.propose(b.id).state == S.APPROVED


def test_reads_and_assumptions(ws):
    m = ws.manager
    node = ws.engine.snapshot("HEAD").nodes["shop/pricing.py::total"]
    tx = start(ws, "a", intended_writes=[WriteEntry(symbol_id="shop/pricing.py::label")],
               reads=[ReadEntry(symbol_id="shop/stock.py::count")],
               assumptions=[Assumption(symbol_id="shop/stock.py::count", kind=AssumptionKind.EXISTS, statement="it exists")])
    reads = {r.symbol_id: r for r in tx.read_set}
    assert reads["shop/pricing.py::total"].source == Source.INFERRED
    assert reads["shop/pricing.py::total"].sig_hash == node.sig_hash
    assert reads["shop/stock.py::count"].source == Source.DECLARED and reads["shop/stock.py::count"].sig_hash
    assert {a.source for a in tx.assumptions if a.symbol_id == node.id} == {Source.INFERRED}
    edit(tx, B)
    tx = m.observe(tx.id)
    assert tx.state == S.ACTIVE and "shop/orders.py::place" in {w.symbol_id for w in tx.actual_writes}
    # derived from written code is still a derivation
    assert Source.OBSERVED not in {r.source for r in tx.read_set}


def test_observed_reads_need_instrumentation(ws):
    m = ws.manager
    tx = start(ws, "a", B)
    m.record_reads(tx.id, ["shop/stock.py", "no/such.py"])
    tx = m.trace(tx.id, ["tests/test_orders.py"])
    seen = {r.symbol_id for r in tx.read_set if r.source == Source.OBSERVED}
    assert {"shop/stock.py", "shop/pricing.py::total"} <= seen and "no/such.py" not in seen
    tx = m.observe(tx.id)
    assert seen <= {r.symbol_id for r in tx.read_set if r.source == Source.OBSERVED}


def test_early_warning_from_declarations(ws):
    m = ws.manager
    a = start(ws, "a", intended_writes=[WriteEntry(symbol_id="shop/pricing.py::total")])
    b = start(ws, "b", assumptions=[Assumption(symbol_id="shop/pricing.py::total", kind=AssumptionKind.SIGNATURE,
                                               statement="total(net) keeps working")],
              intended_writes=[WriteEntry(symbol_id="shop/pricing.py::label")])
    [c] = m.conflicts(b.id)
    assert (c.tx_a, c.tx_b, c.status.value) == (a.id, b.id, "suspected")
    assert "keeps working" in m.notifications(b.id)[0].message and m.notifications(a.id) == []


def test_crash_after_integration_is_recognised(ws, monkeypatch):
    m = ws.manager
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    m.propose(tx.id)
    monkeypatch.setattr(m, "_finish", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        m.commit(tx.id)
    monkeypatch.undo()
    head = ws.git.head()
    assert tx.id in ws.git.run("log", "-1", "--format=%B") and TRAILER in ws.git.run("log", "-1", "--format=%B")
    assert m.commit(tx.id).state == S.COMMITTED and ws.git.head() == head


def test_interrupted_validation_recovers(ws, monkeypatch):
    m = ws.manager
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 0\n"})
    m._move(tx.id, S.PROPOSED, "")  # as if the process had been killed here
    assert m.propose(tx.id).state == S.APPROVED
    monkeypatch.setattr(ws.detector, "detect_against_trunk", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        m.propose(start(ws, "b", {"shop/x.py": "x = 1\n"}).id)
    assert m.list()[-1].state == S.ACTIVE


def test_nothing_to_propose_and_user_files(ws):
    m = ws.manager
    tx = start(ws, "a")
    with pytest.raises(ValueError, match="no changes"):
        m.propose(tx.id)
    assert not (ws.root / ".gitignore").exists()
    assert ws.git.run("status", "--porcelain") == ""
    assert "/.helix-state/" in (ws.root / ".git/info/exclude").read_text().splitlines()
    write(ws.root / ".helix-state/worktrees" / tx.id, {"shop/__pycache__/x.pyc": "junk", "shop/z.py": "z = 1\n"})
    m.propose(tx.id, verify=False)
    m.commit(tx.id)
    assert [f for _, f, _ in ws.git.log(limit=1)[0].files] == ["shop/z.py"]


def test_contract_versions(ws):
    m = ws.manager
    a = start(ws, "a", A)
    m.propose(a.id)
    m.commit(a.id)
    old, new = ws.contracts.history("shop/pricing.py::total")
    assert (old.version, new.version, new.owner_tx) == (1, 2, a.id)
    assert any("currency" in x for x in ws.contracts.compare(old, new))
    assert ws.contracts.publish("shop/pricing.py::total").version == 2


# --------------------------------------------------------------------- ablations


def test_ablations(repo):
    def run(*off, policy=None):
        config = WorkspaceConfig.ablate(*off)
        if policy:
            config.verify = replace(config.verify, policy=policy)
        with Workspace(repo.root, config) as ws:
            m = ws.manager
            a, b = start(ws, "a", A), start(ws, "b", B)
            m.observe(a.id)
            m.observe(b.id)
            before = {s.name for c in m.conflicts(b.id) for s in c.signals}
            assert m.propose(a.id).state == S.APPROVED
            full = ws.store.get(VerificationReport, ws.store.get(Validation, a.id).report_id)
            m.commit(a.id)
            after = m.get(b.id).state
            notes = [n for n in m.notifications(b.id) if a.id in n.message and "committed" in n.message]
            contracts = len(ws.store.all(Contract))
            final = m.propose(b.id)
            for t in m.list(True):
                m.abort(t.id)
            ws.git.run("reset", "-q", "--hard", base)
            for c in ws.store.all(Contract):
                ws.store.delete(Contract, c.id)
            return before, after, notes, contracts, final.state, full

    base = repo.head()
    signals, state, notes, contracts, final, full = run(policy="selective")
    assert "call_incompatible" in signals and state == S.NEEDS_REVISION and notes and contracts
    assert full.selected_tests < full.total_tests

    signals, _, _, _, final, _ = run("semantic_graph")
    assert signals == set() and final == S.NEEDS_REVISION  # no common file; running the tests still finds it

    signals, _, _, contracts, final, _ = run("contracts")
    assert signals <= {"read_version_mismatch", "co_change", "transitive_dependency"} and signals and contracts == 0
    assert final == S.NEEDS_REVISION

    _, state, notes, _, final, _ = run("context_invalidation")
    assert state == S.ACTIVE and notes == [] and final == S.NEEDS_REVISION

    *_, full = run("selective_verification")
    assert full.selected_tests == full.total_tests
    assert WorkspaceConfig.ablate("selective_verification").verify.policy == "full"


def test_default_policy_runs_a_short_suite_completely(ws):
    assert ws.config.verify.policy == "auto"
    a = start(ws, "a", A)
    assert ws.manager.propose(a.id).state == S.APPROVED
    report = ws.store.get(VerificationReport, ws.store.get(Validation, a.id).report_id)
    assert 0 < report.selected_tests == report.total_tests


def test_file_overlap_is_all_that_is_left(ws):
    ws.config = WorkspaceConfig.ablate("semantic_graph")
    m = ws.manager
    a = start(ws, "a", {"shop/pricing.py": "# top\n" + PRICING})
    b = start(ws, "b", {"shop/pricing.py": PRICING + "\n# bottom\n"})
    m.observe(a.id)
    m.observe(b.id)
    [c] = m.conflicts()
    assert [s.name for s in c.signals] == ["file_overlap"]
    with pytest.raises(ValueError):
        WorkspaceConfig.ablate("everything")


# --------------------------------------------------------------------- lifecycle


@pytest.mark.parametrize("seed", range(3))
def test_random_operations_never_reach_an_illegal_state(ws, seed):
    """Static checks only, to make many steps affordable. Every state change is checked in the event log."""
    rnd, m = random.Random(seed), ws.manager
    contents = [A["shop/pricing.py"], PRICING + f"\n\ndef more_{seed}():\n    return 2\n", B["shop/orders.py"],
                "def count(sku):\n    return 3\n", "def broken(:\n"]
    names = ["shop/pricing.py", "shop/orders.py", "shop/stock.py", "shop/new.py"]
    ids = []
    for _ in range(45):
        op = rnd.choice(["register", "edit", "edit", "observe", "propose", "propose", "commit", "commit", "rebase",
                         "abort", "reopen", "declare"])
        try:
            if op == "register" and len(m.list(True)) < 4:
                ids.append(m.register(f"a{len(ids)}", "t", depends_on=rnd.sample(ids, 1) if ids and rnd.random() < 0.2 else None).id)
                continue
            if not ids:
                continue
            tx = m.get(rnd.choice(ids))
            if op == "edit" and tx.worktree:
                edit(tx, {rnd.choice(names): rnd.choice(contents)})
            elif op == "propose":
                m.propose(tx.id, verify=False)
            elif op == "abort" and rnd.random() < 0.3:
                m.abort(tx.id)
            elif op == "reopen":
                m.reopen(tx.id, "go")
            elif op == "declare":
                m.declare(tx.id, writes=[WriteEntry(symbol_id="shop/pricing.py::total")])
            elif op in ("observe", "commit", "rebase"):
                getattr(m, op)(tx.id)
        except ValueError:  # refused, which includes IllegalTransition
            pass
        for t in m.list():
            assert t.state not in (S.PROPOSED, S.VALIDATING)
            assert (t.worktree is None) == (t.state in TERMINAL)
            assert bool(t.evidence) == (t.state in (S.APPROVED, S.COMMITTED))
    now = {}
    events: list[Event] = ws.store.events(limit=100000)
    for e in events:
        if e.type == "tx.registered":
            now[e.ref] = S.REGISTERED
        elif e.type == "tx.state":
            assert e.data["old"] == now[e.ref].value and S(e.data["new"]) in TRANSITIONS[now[e.ref]]
            now[e.ref] = S(e.data["new"])
    assert now == {t.id: t.state for t in ws.store.all(Transaction)}
    committed = [t for t in m.list() if t.state == S.COMMITTED]
    assert len(ws.git.log("main")) == 1 + len(committed)
    assert ws.git.run("status", "--porcelain") == ""
    assert not [e for e in events if e.type == "commit.followup_failed"], events
