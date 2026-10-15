"""Regressions for docs/reviews/transactions-correctness.md, by number. Static checks only, so they are quick; the ones
that need test runs are in test_evidence.py. They use nothing that did not exist when the review was written, so that
they could be shown to fail on that version."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from shopfiles import A, B, B_FIXED, STOCK, by_hand, edit, on, start, unread

from helix.core.models import Assumption, TxState
from helix.transactions import gitops
from helix.transactions.states import IllegalTransition, Validation
from helix.workspace import Workspace

S = TxState


def approve(ws, tx):
    out = ws.manager.propose(tx.id, verify=False)
    assert out.state == S.APPROVED, out.decision_reason
    return out


def land(ws, tx, **kw):
    approve(ws, tx)
    out = ws.manager.commit(tx.id, **kw)
    assert out.state == S.COMMITTED, out.decision_reason
    return out


def waiting(ws, tx):
    return ws.store.get(Validation, tx.id).waiting_on


def everywhere(ws, text):
    """Is this text in any commit that a ref or a file of ours still holds?"""
    return bool(ws.git.run("log", "--all", f"-S{text}", "--format=%h")) or any(
        p.is_file() and text in p.read_text(errors="replace") for p in (ws.root / ".helix-state").rglob("*")
        if "genome.db" not in p.name)


# ----------------------------------------------------------------- 1, 3, 13, 14: the user's checkout


@pytest.mark.parametrize("fault", ["moved", "killed"])
def test_1_nothing_is_left_in_the_checkout(ws, fault):
    m, g = ws.manager, ws.git
    by_hand(ws, {".gitattributes": "shop/late.py filter=slow\n"})
    tx = start(ws, "a", {**STOCK, "shop/late.py": "def late():\n    return 1\n"})
    approve(ws, tx)
    script = ws.root.parent / "smudge.sh"  # runs while Git writes the files
    act = {"moved": f"unset GIT_INDEX_FILE GIT_DIR GIT_WORK_TREE\ncd '{ws.root}' && n=$(git commit-tree HEAD^{{tree}} -p HEAD -m 'by "
                    "hand') && git update-ref refs/heads/main $n", "killed": "kill -9 $PPID"}[fault]
    script.write_text(f"#!/bin/sh\ncat\n[ -e '{script}.done' ] && exit\ntouch '{script}.done'\n{act}\n")
    script.chmod(0o755)
    g.run("config", "filter.slow.smudge", str(script))
    g.run("config", "filter.slow.clean", "cat")
    try:
        m.commit(tx.id)
    except Exception:
        assert m.get(tx.id).state == S.APPROVED
    assert g.run("status", "--porcelain") == "" and not (ws.root / ".git/index.lock").exists()
    (ws.root / "mine.txt").write_text("m")
    subprocess.run("git add mine.txt && git commit -qm mine", shell=True, cwd=ws.root, check=True)
    assert g.run("show", "--name-only", "--format=", "HEAD").split() == ["mine.txt"]
    if m.get(tx.id).state != S.COMMITTED:
        assert m.commit(tx.id).state == S.COMMITTED
    assert "shop/late.py" in on(ws) and "mine.txt" in on(ws) and g.run("status", "--porcelain") == ""


def test_3_ignored_files_survive(ws):
    by_hand(ws, {".gitignore": "local.cfg\n"})
    (ws.root / "local.cfg").write_text("the user's own\n")
    tx = start(ws, "a", {".gitignore": "", "local.cfg": "agent\n"})
    approve(ws, tx)
    head = ws.git.head()
    with pytest.raises(Exception, match="overwritten"):
        ws.manager.commit(tx.id)
    assert (ws.root / "local.cfg").read_text() == "the user's own\n" and ws.git.head() == head
    (ws.root / "local.cfg").rename(ws.root.parent / "local.cfg")
    assert ws.manager.commit(tx.id).state == S.COMMITTED


def test_13_a_switched_checkout_does_not_get_the_commit(ws, monkeypatch):
    m, tx = ws.manager, start(ws, "a", STOCK)
    approve(ws, tx)
    old, real, calls = ws.git.head(), gitops.require_clean, []

    def check(*a):
        out = real(*a)
        calls.append(1)
        if len(calls) == 2:
            ws.git.run("checkout", "-qb", "feature")
        return out

    monkeypatch.setattr(gitops, "require_clean", check)
    try:
        m.commit(tx.id)
    except Exception:
        pass
    assert ws.git.resolve("feature") == old
    assert (ws.git.resolve("main") != old) == (m.get(tx.id).state == S.COMMITTED)
    assert ws.git.run("status", "--porcelain") == ""


def test_14_a_rebase_of_the_trunk_is_not_disturbed(ws):
    m, tx = ws.manager, start(ws, "a", STOCK)
    by_hand(ws, {"u1.txt": "1"}, "u1")
    by_hand(ws, {"u2.txt": "2"}, "u2")
    env = {**os.environ, "GIT_SEQUENCE_EDITOR": "echo break >", "GIT_EDITOR": "true"}
    subprocess.run(["git", "rebase", "-i", "HEAD~1"], cwd=ws.root, env=env, capture_output=True)
    approve(ws, tx)
    old = ws.git.resolve("main")
    with pytest.raises(Exception, match="being rebased"):
        m.commit(tx.id)
    assert ws.git.resolve("main") == old
    subprocess.run(["git", "rebase", "--abort"], cwd=ws.root, check=True)
    assert m.commit(tx.id).state == S.COMMITTED


# ----------------------------------------------------------------- 2: commits that are not on the trunk


def test_2_unfinished_work_of_a_feature_branch_stays_there(ws):
    m = ws.manager
    start(ws, "keeps the trunk on main", STOCK)
    ws.git.run("checkout", "-qb", "feature")
    by_hand(ws, {"shop/half_done.py": "WIP = 1\n"}, "private")
    tx = start(ws, "a", {"shop/orders.py": "def place(items):\n    return len(items) + 0\n"})
    land(ws, tx)
    assert "shop/half_done.py" not in on(ws)
    assert any("does not contain them" in n.message for n in m.notifications(tx.id, False))  # and it was said
    with pytest.raises(ValueError, match="not on 'main'"):
        m.register("b", "b", base="feature")


@pytest.mark.parametrize("when", ["before propose", "after approval"])
def test_2_what_was_taken_off_the_trunk_does_not_come_back(ws, when):
    m = ws.manager
    by_hand(ws, {"private.txt": "oops\n", "shop/extra.py": "E = 1\n"}, "feature x")
    tx = start(ws, "a", STOCK)
    if when == "after approval":
        approve(ws, tx)
    ws.git.run("rm", "-q", "private.txt")
    ws.git.run("commit", "-q", "--amend", "-m", "feature x")
    out = m.propose(tx.id, verify=False) if when == "before propose" else m.commit(tx.id)
    assert out.state == S.NEEDS_REVISION and "rewritten" in out.decision_reason
    assert [n for n in unread(ws, tx) if n.action.startswith("Rebase")]
    assert m.rebase(tx.id).state == S.ACTIVE
    assert not (Path(tx.worktree) / "private.txt").exists()
    land(ws, tx)
    assert "private.txt" not in on(ws) and "shop/extra.py" in on(ws) and "+ 0" in ws.git.show("main", "shop/stock.py").decode()


def test_2_another_target_does_not_get_the_trunk_as_well(ws):
    ws.git.run("branch", "release")
    by_hand(ws, {"shop/only_main.py": "x = 1\n"})
    tx = start(ws, "a", STOCK)
    approve(ws, tx)
    old = ws.git.resolve("release")
    with pytest.raises(ValueError, match="'release' lacks 1 commit"):
        ws.manager.commit(tx.id, target_branch="release")
    assert ws.git.resolve("release") == old and ws.manager.get(tx.id).state == S.APPROVED


# ----------------------------------------------------------------- 4, 5, 7: the agent's worktree


def test_4_work_saved_while_the_commit_revalidates(ws, monkeypatch):
    m, tx = ws.manager, start(ws, "a", STOCK)
    approve(ws, tx)
    by_hand(ws, {"NOTES.md": "x"})
    real = m._against_trunk
    monkeypatch.setattr(m, "_against_trunk", lambda *a, **k: (edit(tx, {"shop/later.py": "LATER = 1\n"}), real(*a, **k))[1])
    try:
        m.commit(tx.id)
    except ValueError as e:
        assert "changed after it was approved" in str(e)
    assert everywhere(ws, "LATER")
    assert "shop/later.py" not in on(ws)


@pytest.mark.parametrize("end", ["commit", "abort"])
def test_4_work_saved_at_the_very_end(ws, monkeypatch, end):
    m, tx = ws.manager, start(ws, "a", STOCK)
    approve(ws, tx)
    real = m._finish

    def finish(*a, **k):
        edit(tx, {"shop/later.py": "LATER = 1\n"})
        return real(*a, **k)

    monkeypatch.setattr(m, "_finish", finish)
    if end == "abort":
        edit(tx, {"shop/later.py": "LATER = 1\n"})
        m.abort(tx.id)
    else:
        assert m.commit(tx.id).state == S.COMMITTED
    assert "shop/later.py" not in on(ws)
    refs = ws.git.run("for-each-ref", "--format=%(refname)", f"refs/helix/backup/{tx.id}/").split()
    assert refs and "LATER" in ws.git.show(refs[-1], "shop/later.py").decode()
    assert any(refs[-1] in n.message for n in m.notifications(tx.id, False))  # its owner is told where
    assert not Path(tx.worktree).exists() and tx.id not in ws.git.run("branch")


def test_4_work_saved_during_a_rebase(ws, monkeypatch):
    m, tx = ws.manager, start(ws, "a", STOCK)
    by_hand(ws, {"NOTES.md": "x"})
    real = gitops.merge_tree

    def merge(*a):
        edit(tx, {"shop/stock.py": STOCK["shop/stock.py"] + "# LATER\n"})
        return real(*a)

    monkeypatch.setattr(gitops, "merge_tree", merge)
    m.rebase(tx.id)
    assert "LATER" in (Path(tx.worktree) / "shop/stock.py").read_text()
    assert (Path(tx.worktree) / "NOTES.md").exists()


CHILD = """
import sys
from helix.workspace import Workspace
getattr(Workspace(sys.argv[1]).manager, sys.argv[2])(sys.argv[3])
"""


@pytest.mark.parametrize("moment", ["before", "after"])
def test_5_a_rebase_killed_while_git_writes(ws, tmp_path, moment):
    """The process dies with the Git command that rewrites the worktree."""
    m = ws.manager
    by_hand(ws, {"doc.md": "base\n"})
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return len(sku) + 1 - 1\n", "doc.md": "agent text\n"})
    by_hand(ws, {"doc.md": "user text\n"})
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    shim = tmp_path / "bin" / "git"
    shim.parent.mkdir()
    kill = 'case "$PWD $*" in */worktrees/*read-tree*) kill -9 $PPID;; esac\n'
    run = f'"{real}" "$@"; r=$?\n'
    shim.write_text("#!/bin/sh\n" + (kill + run if moment == "before" else run + kill) + "exit $r\n")
    shim.chmod(0o755)
    src = str(Path(gitops.__file__).parents[2])
    env = {**os.environ, "PATH": f"{shim.parent}:{os.environ['PATH']}", "PYTHONPATH": src}
    r = subprocess.run([sys.executable, "-c", CHILD, str(ws.root), "rebase", tx.id], env=env, capture_output=True, text=True)
    assert r.returncode == -9, r.stderr
    out = m.propose(tx.id, verify=False)
    assert out.state == S.NEEDS_REVISION, out.decision_reason
    m.rebase(tx.id)
    w = Path(tx.worktree)
    assert "+ 1 - 1" in (w / "shop/stock.py").read_text() and "agent text" in (w / "doc.md").read_text()
    assert m.propose(tx.id, verify=False).state == S.NEEDS_REVISION  # the markers are still there
    edit(tx, {"doc.md": "both\n"})
    land(ws, tx)
    assert ws.git.show("main", "doc.md") == b"both\n"


def test_7_conflicts_without_markers(ws):
    m = ws.manager
    (ws.root / "img.bin").write_bytes(b"\0base")
    by_hand(ws, {"old.txt": "one\ntwo\n", "keep.txt": "k\n"})
    tx = start(ws, "a", STOCK)
    w = Path(tx.worktree)
    (w / "keep.txt").unlink()
    (w / "old.txt").write_text("one\ntwo agent\n")
    (w / "img.bin").write_bytes(b"\0agent")
    (ws.root / "old.txt").unlink()
    (ws.root / "img.bin").write_bytes(b"\0user")
    by_hand(ws, {"keep.txt": "k user\n"})
    out = m.rebase(tx.id)
    assert out.state == S.NEEDS_REVISION and "git add" in out.decision_reason
    out = m.propose(tx.id, verify=False)
    assert out.state == S.NEEDS_REVISION and all(f in out.decision_reason for f in ("img.bin", "keep.txt", "old.txt"))
    (w / "img.bin").write_bytes(b"\0both")  # settled by a new version, by confirming, and by deleting
    ws.git.run("add", "old.txt", cwd=w)
    out = m.propose(tx.id, verify=False)
    assert out.state == S.NEEDS_REVISION and "keep.txt" in out.decision_reason and "old.txt" not in out.decision_reason
    ws.git.run("rm", "-q", "keep.txt", cwd=w)
    land(ws, tx)
    assert ws.git.show("main", "img.bin") == b"\0both" and "keep.txt" not in on(ws) and "old.txt" in on(ws)


# ----------------------------------------------------------------- 8, 9: always a way out


def test_8_a_person_can_go_on_without_an_aborted_prerequisite(ws):
    m = ws.manager
    p = start(ws, "p")
    tx = start(ws, "a", STOCK, depends_on=[p.id])
    assert m.propose(tx.id, verify=False).state == S.DEFERRED
    m.abort(p.id)
    assert m.get(tx.id).state != S.DEFERRED  # it does not wait for that any more
    assert m.propose(tx.id, verify=False).state == S.ESCALATED
    assert "aborted" in unread(ws, tx)[0].message
    out = m.reopen(tx.id, "go on without it")
    assert out.state == S.ACTIVE and out.depends_on == [] and not unread(ws, tx)
    land(ws, tx)


def test_9_the_peer_lands_while_the_decision_is_written(ws, monkeypatch):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    approve(ws, a)
    real, other = m._settle, Workspace(ws.root)

    def settle(tx_id, state, *x, **k):
        if tx_id == b.id and state in (S.DEFERRED, S.ESCALATED) and m.get(a.id).state == S.APPROVED:
            other.manager.commit(a.id)
        return real(tx_id, state, *x, **k)

    monkeypatch.setattr(m, "_settle", settle)
    out = m.propose(b.id, verify=False)
    assert out.state == S.NEEDS_REVISION and "currency" in out.decision_reason and waiting(ws, b) == []


def test_9_the_peer_loses_its_approval_in_commit(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    approve(ws, a)
    assert m.propose(b.id, verify=False).state == S.DEFERRED
    by_hand(ws, {"shop/orders.py": B["shop/orders.py"].replace("5)", "2)")})
    assert m.commit(a.id).state == S.NEEDS_REVISION
    assert m.get(b.id).state != S.DEFERRED and waiting(ws, b) == []


def test_9_a_prerequisite_that_lands_elsewhere(ws):
    m = ws.manager
    ws.git.run("branch", "release")
    p = start(ws, "p", A)
    a, b = start(ws, "a", STOCK, depends_on=[p.id]), start(ws, "b", B)
    approve(ws, p)
    assert m.propose(a.id, verify=False).state == m.propose(b.id, verify=False).state == S.DEFERRED
    assert m.commit(p.id, "release").state == S.COMMITTED
    assert m.get(a.id).state == m.get(b.id).state == S.ACTIVE
    assert any("'release'" in n.message for n in unread(ws, a)) and any("'release'" in n.message for n in unread(ws, b))
    assert not any("about to land" in n.message for n in unread(ws, b))
    out = m.propose(a.id, verify=False)
    assert out.state == S.ESCALATED and "is not on 'main'" in out.decision_reason
    ws.git.run("merge", "-q", "--ff-only", "release")  # the user brings it to the trunk after all
    m.reopen(a.id, "it is there now")
    land(ws, a)


# ----------------------------------------------------------------- 11, 15: notices and counting


def test_11_notices_end_with_their_reason_and_come_back_with_it(ws):
    m = ws.manager
    by_hand(ws, {".helix.yml": "require_tests: true\n"})
    tx = start(ws, "a", STOCK)

    def required():
        return [n for n in unread(ws, tx) if "requires passing tests" in n.message]

    assert m.propose(tx.id, verify=False).state == S.NEEDS_REVISION and len(required()) == 1
    m.acknowledge(required()[0].id)
    assert m.propose(tx.id, verify=False).state == S.NEEDS_REVISION and not required()  # still the same: no news
    by_hand(ws, {".helix.yml": "require_tests: false\n"})
    approve(ws, tx)
    by_hand(ws, {".helix.yml": "require_tests: true\n"})
    edit(tx, {"shop/stock.py": "def count(sku):\n    return len(sku) + 0 + 0\n"})
    assert m.propose(tx.id, verify=False).state == S.NEEDS_REVISION and len(required()) == 1  # back again: news
    by_hand(ws, {".helix.yml": "require_tests: false\n"})
    approve(ws, tx)
    assert not required()


def test_11_every_release_is_told(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    for n in range(2):
        approve(ws, a)
        assert m.propose(b.id, verify=False).state == S.DEFERRED
        assert not any("nothing holds" in x.message for x in unread(ws, b))
        edit(a, {"shop/x.py": f"x = {n}\n"})
        m.observe(a.id)
        assert m.get(b.id).state == S.ACTIVE
        assert [x for x in unread(ws, b) if "nothing holds" in x.message], n
        for x in unread(ws, b):
            m.acknowledge(x.id)


def test_11_a_rebase_updates_the_notice(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.observe(b.id)
    land(ws, a)
    assert "Rebase" in unread(ws, b)[0].action
    m.rebase(b.id)
    [n] = unread(ws, b)
    assert "Rebase" not in n.action and "currency" in n.message
    edit(b, B_FIXED)
    m.observe(b.id)
    assert not unread(ws, b)


def test_11_one_conflict_one_notice(ws):
    """Two transactions that use what the first one changes land one after the other."""
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    c = start(ws, "c", {"shop/cart.py": "from shop.pricing import total\n\n\ndef cart(n):\n    return total(n, 2)\n"})
    for t in (a, b, c):
        m.observe(t.id)
    for t in (b, c):
        land(ws, t)
        notes = [n for n in unread(ws, a) if n.conflict_id]
        assert len(notes) == len({n.conflict_id for n in notes})
        assert not any("A change on the trunk" in n.message for n in notes)  # it is known who landed
        assert any(b.id in n.message or c.id in n.message for n in notes)


def test_15_repeating_a_rejected_proposal_ends_with_a_person(ws):
    m, tx = ws.manager, start(ws, "b", B)
    land(ws, start(ws, "a", A))
    states = []
    while m.get(tx.id).state != S.ESCALATED:
        states.append(m.propose(tx.id, verify=False).state)
        assert len(states) < 8
    assert states[0] == S.NEEDS_REVISION
    with pytest.raises(IllegalTransition):
        m.propose(tx.id)
    m.reopen(tx.id, "adapt it")
    m.rebase(tx.id)
    edit(tx, B_FIXED)
    land(ws, tx)


def test_15_what_rebase_says_is_not_lost(ws):
    tx = start(ws, "a", STOCK, assumptions=[Assumption(symbol_id="shop/pricing.py::total", kind="signature", statement="total(net, qty)")])
    by_hand(ws, A)
    out = ws.manager.rebase(tx.id)
    assert "assumptions to re-check: total(net, qty)" in out.decision_reason and out.state == S.ACTIVE


# ----------------------------------------------------------------- 12: a crash just after the integration


@pytest.mark.parametrize("then", ["propose", "abort", "commit", "rebase", "observe", "another"])
def test_12_a_landed_transaction_is_recognised_by_every_call(ws, monkeypatch, then):
    m, tx = ws.manager, start(ws, "a", STOCK)
    late = start(ws, "b", {"shop/x.py": "x = 1\n"}, depends_on=[tx.id])
    assert m.propose(late.id, verify=False).state == S.DEFERRED
    approve(ws, tx)
    monkeypatch.setattr(m, "_finish", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        m.commit(tx.id)
    monkeypatch.undo()
    head = ws.git.head()
    if then == "another":
        land(ws, start(ws, "c", {"shop/y.py": "y = 1\n"}))
    else:
        try:
            m.propose(tx.id, verify=False) if then == "propose" else getattr(m, then)(tx.id)
        except IllegalTransition as e:
            assert "committed" in str(e)
    assert m.get(tx.id).state == S.COMMITTED and ws.git.run("log", "--format=%s", "main").count("Work of a") == 1
    assert ws.git.head() == head or then == "another"
    assert m.get(late.id).state == S.ACTIVE  # and what follows a commit was done as well
    assert ws.git.run("status", "--porcelain") == "" and not Path(tx.worktree).exists()
