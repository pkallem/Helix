"""Whole operations (commit, rebase, abort) with a fault at every step boundary: the manager must finish or undo what a dead
process left, in the next call, and say so. What happens to files at each step is tested in more detail in test_carry."""

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from shopfiles import FILES, STOCK, by_hand, edit, on, start, unread, write

from helix.core.gitio import GitError
from helix.core.models import TxState
from helix.transactions import carry, gitops
from helix.transactions.states import Pending, Trash
from helix.workspace import Workspace

S = TxState
WORK = {**STOCK, "shop/new.py": "x = 1\n", "doc.md": "agent\n"}

# Dies at the n-th passage of a step. Steps are those of carry, plus the store and the directory changes around it.
CHILD = """
import os, signal, sys
from helix.transactions import carry, gitops
from helix.workspace import Workspace
root, op, tx, step, n = *sys.argv[1:5], int(sys.argv[5])
left = [n]
def at(name):
    if name == step:
        if left[0] == 0:
            os.kill(os.getpid(), signal.SIGKILL)
        left[0] -= 1
carry._at = at
def around(owner, name):
    real = getattr(owner, name)
    def call(*a, **k):
        at("before " + name)
        out = real(*a, **k)
        at("after " + name)
        return out
    setattr(owner, name, call)
m = Workspace(root).manager
for owner, name in ((m, "_finish"), (m, "_rebased"), (m, "_forward"), (gitops, "retire"), (gitops, "back_up"), (m.store, "delete")):
    around(owner, name)
getattr(m, op)(tx)
"""


def die(ws, op, tx, step, n=0):
    r = subprocess.run([sys.executable, "-c", CHILD, str(ws.root), op, tx.id, step, str(n)], capture_output=True, text=True)
    return r.returncode == -signal.SIGKILL or (r.returncode, r.stderr[-600:])


def tidy(ws):
    """Nothing is left lying around."""
    assert not list((ws.root / ".helix-state/publish").glob("*")) and not ws.store.all(Pending)
    assert not list((ws.root / ".git").rglob("*.lock"))


COMMIT = ["prepared", "index locked", "head locked", "checked", "set aside", "placed", "index written", "before swap", "swapped",
          "index installed", "unlocked", "before _finish", "after _finish", "forgotten", "before retire", "after retire",
          "before _forward", "after _forward", "before delete"]


@pytest.mark.parametrize("then", ["commit", "propose", "observe", "register", "abort"])
@pytest.mark.parametrize("part", range(2))
def test_a_commit_killed_at_any_step(ws, then, part):
    """The five calls that can come next take turns, so that each step meets every one of them over the parts."""
    m, g = ws.manager, ws.git
    turn = ["commit", "propose", "observe", "register", "abort"].index(then)
    for step in COMMIT[turn::5] if part == 0 else COMMIT[(turn + 2) % 5::5]:
        shutil.rmtree(ws.root / "shop/__pycache__", ignore_errors=True)
        tx = start(ws, step, {"shop/stock.py": f"def count(sku):\n    return len(sku) + {len(g.log())}\n", f"shop/{step.replace(' ', '_')}.py": "x = 1\n"})
        waits = start(ws, "w", {"NOTE.md": "w"}, depends_on=[tx.id])
        assert m.propose(waits.id, verify=False).state == S.DEFERRED
        assert m.propose(tx.id, verify=False).state == S.APPROVED
        old = g.resolve("main")
        assert die(ws, "commit", tx, step) is True, step
        landed = g.resolve("main") != old
        assert landed == (COMMIT.index(step) >= COMMIT.index("swapped")), step
        if m.get(tx.id).state == S.COMMITTED or then == "register":
            start(ws, "other")
        elif then in ("abort", "observe") and landed:
            with pytest.raises(ValueError, match="is committed"):
                getattr(m, then)(tx.id)
        else:
            m.propose(tx.id, verify=False) if then == "propose" else getattr(m, then)(tx.id)
        now = m.get(tx.id)
        assert (now.state == S.COMMITTED) == (landed or then == "commit"), (step, now.state)
        assert g.run("log", "--format=%s", "main").split("\n").count(f"Work of {step}") == int(landed or then == "commit")
        assert g.run("status", "--porcelain") == "" and "interrupted" in " ".join(
            n.message for n in m.notifications(tx.id, False)) + ("interrupted" if COMMIT.index(step) > COMMIT.index("after _finish") else ""), step
        tidy(ws)
        if now.state not in (S.COMMITTED, S.ABORTED):
            assert m.propose(tx.id, verify=False).state == S.APPROVED and m.commit(tx.id).state == S.COMMITTED
        assert m.get(waits.id).state != S.DEFERRED, step
        for t in m.list(active_only=True):
            m.abort(t.id)
        assert g.run("branch", "--list", "rg/*") == ""


REBASE = ["prepared", "index locked", "head locked", "checked", "set aside", "placed", "index written", "before swap", "swapped",
          "index installed", "unlocked", "before _rebased", "after _rebased", "forgotten", "after back_up"]


@pytest.mark.parametrize("part", range(4))
def test_a_rebase_killed_at_any_step(ws, part):
    m = ws.manager
    by_hand(ws, {"doc.md": "base\n"})
    for step in REBASE[part::4]:
        tx = start(ws, step, {**WORK, "loose.cfg": "untracked\n"})
        by_hand(ws, {"doc.md": f"user {step}\n", f"{step}.txt": "theirs\n"})
        assert die(ws, "rebase", tx, step) is True, step
        done = REBASE.index("swapped") <= REBASE.index(step) < REBASE.index("after back_up")
        out = m.propose(tx.id, verify=False)
        assert out.state == S.NEEDS_REVISION, step  # a clash with the trunk before, open conflicts after
        if step not in ("after back_up", "forgotten"):
            assert any("interrupted" in n.message for n in unread(ws, tx)), step
        w = Path(tx.worktree)
        assert ("<<<<<<<" in (w / "doc.md").read_text()) == done and (w / f"{step}.txt").exists() == done, step
        if not done:
            assert m.rebase(tx.id).state == S.NEEDS_REVISION
        assert "agent\n" in (w / "doc.md").read_text() and "+ 0" in (w / "shop/stock.py").read_text()
        assert (w / "loose.cfg").read_text() == "untracked\n"
        assert m.propose(tx.id, verify=False).state == S.NEEDS_REVISION
        edit(tx, {"doc.md": "settled\n"})
        assert m.propose(tx.id, verify=False).state == S.APPROVED, step
        m.abort(tx.id)
        tidy(ws)


@pytest.mark.parametrize("step", ["before retire", "after retire", "before back_up", "after back_up", "before delete"])
def test_an_abort_killed_at_any_step(ws, step):
    tx = start(ws, "a", WORK)
    assert die(ws, "abort", tx, step) is True
    start(ws, "b")
    out = ws.manager.get(tx.id)
    [ref] = ws.git.run("for-each-ref", "--format=%(refname)", f"refs/helix/backup/{tx.id}/").split()
    assert out.state == S.ABORTED and ws.git.show(ref, "doc.md") == b"agent\n"
    assert any(ref in n.message for n in ws.manager.notifications(tx.id, False))
    assert not Path(tx.worktree).exists() and ws.git.run("branch", "--list", f"rg/{tx.id}") == ""
    tidy(ws)


def test_edits_and_a_moving_trunk_during_a_commit(ws, monkeypatch):
    """The user goes on working in the checkout while a transaction lands."""
    m, g = ws.manager, ws.git
    by_hand(ws, {"doc.md": "base\n"})
    for n, step in enumerate(["prepared", "checked", "set aside", "placed", "before swap", "swapped"]):
        tx = start(ws, step, {"doc.md": f"agent {n}\n", f"new{n}.py": "x = 1\n"})
        assert m.propose(tx.id, verify=False).state == S.APPROVED
        old, hits, moved = g.resolve("main"), [], []

        def at(name):
            if name == step and not hits:
                hits.append(1)
                (ws.root / "doc.md").write_text(f"PRECIOUS {n}\n")

        monkeypatch.setattr(carry, "_at", at)
        try:
            out = m.commit(tx.id)
            assert out.state == S.COMMITTED
        except ValueError:
            assert g.resolve("main") == old and m.get(tx.id).state == S.APPROVED
        monkeypatch.undo()
        kept = [p for p in (ws.root / ".helix-state/kept").rglob("doc.md") if f"PRECIOUS {n}" in p.read_text()]
        assert (ws.root / "doc.md").read_text() == f"PRECIOUS {n}\n" or kept, step
        if kept:
            assert any(str(kept[0].parent) in x.message for x in m.notifications(tx.id, False))
        g.run("checkout", "doc.md")
        assert g.run("status", "--porcelain") == ""

        def move(name):  # an empty commit from elsewhere, once
            if name == step and len(hits) == 1:
                hits.append(1)
                sha = g.run("commit-tree", "main^{tree}", "-p", "main", "-m", "elsewhere").strip()
                try:
                    g.run("update-ref", "refs/heads/main", sha)
                    moved.append(sha)
                except GitError as e:  # Git keeps the user from moving a branch that is half-way
                    assert "HEAD.lock" in str(e) and name != "prepared"

        if m.get(tx.id).state != S.COMMITTED:
            monkeypatch.setattr(carry, "_at", move)
            assert m.commit(tx.id).state == S.COMMITTED  # validated again on the new head, in the same call
            monkeypatch.undo()
            assert g.run("log", "-2", "--format=%s", "main").split("\n")[:2] == [
                f"Work of {step}", "elsewhere" if moved else g.run("log", "-1", "--format=%s", old).strip()]
        assert g.run("status", "--porcelain") == "" and f"new{n}.py" in on(ws)
    tidy(ws)


def test_an_edit_during_a_rebase_is_taken_along(ws, monkeypatch):
    m = ws.manager
    for n, step in enumerate(["prepared", "checked", "set aside", "placed", "before swap"]):
        tx = start(ws, step, STOCK)
        by_hand(ws, {"shop/stock.py": "# theirs\n" + ("def count(sku):\n    return len(sku)\n" if n % 2 else "\ndef count(sku):\n    return len(sku)\n")})
        hits = []

        def at(name):
            if name == step and not hits:
                hits.append(1)
                edit(tx, {"shop/stock.py": STOCK["shop/stock.py"] + "# PRECIOUS\n", "mine.txt": "mine\n"})

        monkeypatch.setattr(carry, "_at", at)
        m.rebase(tx.id)
        monkeypatch.undo()
        w = Path(tx.worktree)
        assert (w / "mine.txt").read_text() == "mine\n"
        assert "PRECIOUS" in (w / "shop/stock.py").read_text(), step
        # An old version saved over the merged file stands, as it would a second later, but its owner is told.
        assert "theirs" in (w / "shop/stock.py").read_text() or any("shop/stock.py" in x.message for x in unread(ws, tx)), step
        m.abort(tx.id)


def test_a_full_store_after_the_swap(ws, monkeypatch):
    """The branch moved and then nothing can be written, as on a full disk."""
    m, tx = ws.manager, start(ws, "a", WORK)
    assert m.propose(tx.id, verify=False).state == S.APPROVED
    real = ws.store.put
    monkeypatch.setattr(ws.store, "put", lambda doc, *a: (_ for _ in ()).throw(OSError(28, "No space left on device"))
                        if type(doc).__name__ == "Pending" else real(doc, *a))
    with pytest.raises(OSError):
        m.commit(tx.id)
    monkeypatch.undo()
    assert m.get(tx.id).state == S.APPROVED and ws.git.run("log", "-1", "--format=%s", "main").strip() == "Work of a"
    assert m.commit(tx.id).state == S.COMMITTED
    assert ws.git.run("log", "--format=%s", "main").count("Work of a") == 1
    tidy(ws)


def test_a_closed_worktree_is_looked_at_again_before_it_is_deleted(ws):
    """A program whose working directory it was can still write there."""
    m, tx = ws.manager, start(ws, "a", {**WORK, ".gitignore": "*.cfg\n", "secret.cfg": "ignored\n"})
    inside = os.open(tx.worktree, os.O_RDONLY)
    assert m.propose(tx.id, verify=False).state == S.APPROVED and m.commit(tx.id).state == S.COMMITTED
    assert any("secret.cfg" in n.message for n in m.notifications(tx.id))
    fd = os.open("late.txt", os.O_WRONLY | os.O_CREAT, dir_fd=inside)
    os.write(fd, b"LATE\n")
    os.close(fd)
    [t] = ws.store.all(Trash)
    assert t.until > 6 * 86400
    ws.store.put(t.model_copy(update={"until": 0.0}))
    start(ws, "b")
    assert not ws.store.all(Trash) and not (ws.root / ".helix-state/trash" / tx.id).exists()
    [ref] = ws.git.run("for-each-ref", "--format=%(refname)", f"refs/helix/backup/{tx.id}/").split()
    assert ws.git.show(ref, "late.txt") == b"LATE\n" and any(ref in n.message for n in m.notifications(tx.id))
    os.close(inside)


def test_other_worktrees_stay_registered(ws, tmp_path):
    """Such as one on a disk that is not mounted at the moment."""
    ws.git.run("worktree", "add", "-q", "-b", "theirs", str(tmp_path / "theirs"))
    (tmp_path / "theirs").rename(tmp_path / "unmounted")
    ws.manager.abort(start(ws, "a", WORK).id)
    (tmp_path / "unmounted").rename(tmp_path / "theirs")
    assert ws.git.run("status", "--porcelain", cwd=tmp_path / "theirs") == ""


def test_an_agent_on_somebody_elses_branch(ws):
    ws.git.run("branch", "feature")
    m, tx = ws.manager, start(ws, "a", WORK)
    ws.git.run("switch", "-q", "feature", cwd=tx.worktree)
    old = ws.git.resolve("feature")
    for op in (m.propose, m.rebase):
        with pytest.raises(ValueError, match="git switch --detach"):
            op(tx.id)
    assert ws.git.resolve("feature") == old
    ws.git.run("switch", "-q", "--detach", cwd=tx.worktree)
    by_hand(ws, {"NOTES.md": "x"})
    m.rebase(tx.id)  # also without a branch
    assert m.propose(tx.id, verify=False).state == S.APPROVED and m.commit(tx.id).state == S.COMMITTED
    assert ws.git.resolve("feature") == old and "doc.md" in on(ws)


def test_a_trunk_that_was_renamed(ws):
    m, tx = ws.manager, start(ws, "a", STOCK)
    ws.git.run("branch", "-m", "main", "trunk")
    with pytest.raises(ValueError, match="no branch 'main' any more"):
        m.propose(tx.id, verify=False)
    ws.git.run("branch", "main")
    assert m.propose(tx.id, verify=False).state == S.APPROVED and m.commit(tx.id).state == S.COMMITTED


def test_locks_die_with_the_swap_and_not_before(tmp_path):
    """A child that was given the descriptor keeps the lock, so nobody recovers while an orphaned update-ref still runs."""
    lock = tmp_path / "l"
    with gitops.file_lock(lock, 1) as fd:
        p = subprocess.Popen(["sleep", "2"], pass_fds=(fd,))
    with pytest.raises(gitops.LockTimeout):
        with gitops.file_lock(lock, 0):
            pass
    p.wait()
    with gitops.file_lock(lock, 0):
        pass


def test_a_second_workspace_sees_the_same(ws):
    tx = start(ws, "a", WORK)
    with Workspace(ws.root) as other:
        assert other.manager.propose(tx.id, verify=False).state == S.APPROVED
        assert other.manager.commit(tx.id).state == S.COMMITTED
    assert ws.manager.get(tx.id).state == S.COMMITTED


@pytest.mark.skipif(sys.platform != "darwin", reason="makes a small disk with hdiutil")
@pytest.mark.parametrize("op", ["commit", "rebase", "propose"])
def test_a_full_disk(tmp_path, op):
    """A real one, with less and less room left, so that writing fails at different steps."""
    img, mnt = tmp_path / "d.dmg", tmp_path / "mnt"
    make = subprocess.run(["hdiutil", "create", "-quiet", "-size", "60m", "-fs", "HFS+", "-volname", "rgtest", str(img)])
    if make.returncode or subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mnt), str(img)]).returncode:
        pytest.skip("hdiutil does not work here")
    big = "".join(f"line {i} {i * i}\n" for i in range(60000))
    try:
        root = mnt / "repo"
        write(root, {**FILES, "data/base.txt": "b\n"})
        for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"],
                    ["add", "-A"], ["commit", "-qm", "base"]):
            subprocess.run(["git", *cmd], cwd=root, check=True)
        with Workspace(root) as ws:
            m, g = ws.manager, ws.git
            tx = start(ws, "a", {**STOCK, "data/big.txt": big})
            if op == "commit":
                assert m.propose(tx.id, verify=False).state == S.APPROVED
            else:
                by_hand(ws, {"NOTES.md": "n"})
            failed = 0
            for margin in (1_600_000, 1_200_000, 900_000, 700_000, 400_000, 150_000, 0):
                if op == "propose":
                    edit(tx, {"n.txt": str(margin)})  # so that there is something to do again
                fill, free = mnt / "fill", shutil.disk_usage(mnt).free
                try:
                    with open(fill, "wb", buffering=0) as f:
                        f.write(b"\1" * max(0, free - margin))
                        while margin == 0 and f.write(b"\1" * 4096):
                            pass
                except OSError:
                    pass
                try:
                    m.propose(tx.id, verify=False) if op == "propose" else getattr(m, op)(tx.id)
                except Exception:  # noqa: BLE001 - whatever it was, nothing may be lost
                    failed += 1
                fill.unlink()
                landed = "data/big.txt" in on(ws)
                assert g.run("log", "--format=%s", "main").count("Work of a") == landed <= (op == "commit")
                if not landed:
                    assert (Path(tx.worktree) / "data/big.txt").read_text() == big, margin
            assert failed
            if m.get(tx.id).state != S.COMMITTED:
                assert m.propose(tx.id, verify=False).state == S.APPROVED
                assert m.commit(tx.id).state == S.COMMITTED
            assert g.show("main", "data/big.txt").decode() == big and g.run("status", "--porcelain") == ""
            assert g.run("log", "--format=%s", "main").count("Work of a") == 1
            tidy(ws)
    finally:
        subprocess.run(["hdiutil", "detach", "-quiet", "-force", str(mnt)])


def test_nothing_that_ends_one_transaction_touches_the_worktree_of_another(ws, monkeypatch):
    """Landing, aborting, rebasing, emptying the trash, and all that killed at some step and completed by a third."""
    m, g = ws.manager, ws.git
    other = start(ws, "other", {**WORK, ".gitignore": "*.cfg\n", "mine.cfg": "ignored\n", "loose.txt": "untracked\n"})
    g.run("add", "doc.md", cwd=other.worktree)
    g.run("worktree", "add", "-q", "-b", "theirs", str(ws.root.parent / "theirs"))

    def state():
        out = {}
        for w in (Path(other.worktree), ws.root.parent / "theirs"):
            out |= {p: (p.read_bytes(), p.stat().st_ino) for p in w.rglob("*") if p.is_file()}
            out[w] = (g.run("status", "--porcelain", "--ignored", cwd=w), g.run("symbolic-ref", "HEAD", cwd=w), str(w) in g.run("worktree", "list"))
        return out

    before = state()
    for n, (op, step) in enumerate([("commit", None), ("abort", None), ("rebase", None), ("commit", "placed"), ("commit", "before retire"),
                                    ("commit", "after retire"), ("abort", "before retire"), ("abort", "after retire"), ("rebase", "placed")]):
        tx = start(ws, f"t{n}", {f"n{n}.py": f"x = {n}\n"})
        if op == "commit":
            assert m.propose(tx.id, verify=False).state == S.APPROVED
        else:
            by_hand(ws, {f"u{n}.txt": "u\n"})
        if step:
            assert die(ws, op, tx, step) is True, (op, step)
        else:
            getattr(m, op)(tx.id)
        assert state() == before, (op, step)
        for t in ws.store.all(Trash):
            ws.store.put(t.model_copy(update={"until": 0.0}))
        third = start(ws, "third")  # completes what was left, empties the trash
        assert state() == before, (op, step)
        for t in (third, tx):
            if m.get(t.id).state not in (S.COMMITTED, S.ABORTED):
                m.abort(t.id)
        assert state() == before, (op, step)
    assert m.propose(other.id, verify=False).state == S.APPROVED and m.commit(other.id).state == S.COMMITTED
    assert "loose.txt" in on(ws) and "mine.cfg" not in on(ws)
