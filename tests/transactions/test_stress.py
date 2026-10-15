"""Several processes with agents, one of them killed again and again, and a user who works in the same checkout with plain Git."""

import random
import signal
import subprocess
import sys
import time
from pathlib import Path

from shopfiles import write

from helix.core.models import TxState
from helix.transactions.states import Pending, Validation

AGENT = """
import random, sys, time
from pathlib import Path
from helix.core.gitio import GitError
from helix.transactions.gitops import LockTimeout
from helix.core.models import TxState as S
from helix.workspace import Workspace
root, name, stop = sys.argv[1], sys.argv[2], Path(sys.argv[3])
random.seed(name)
m = Workspace(root).manager
n = 0
for t in m.list(active_only=True):
    if t.agent_id == name:   # back after a kill: finish or give up what was under way
        try:
            m.commit(t.id) if t.state == S.APPROVED else m.abort(t.id)
        except (ValueError, LockTimeout, GitError) as e:
            print(type(e).__name__, str(e)[:300], flush=True)
while not stop.exists():
    n += 1
    tx = m.register(name, f"{name} {time.time_ns()}")
    w = Path(tx.worktree)
    f = w / f"agents/{name}_{n % 3}.py"
    f.parent.mkdir(exist_ok=True)
    f.write_text(f"def f():\\n    return {time.time_ns()}\\n")
    if n % 3 == 0:
        (w / "shared.txt").write_text((w / "shared.txt").read_text() + tx.id + "\\n")   # these clash now and then
    for _ in range(30):
        try:
            if m.get(tx.id).state != S.APPROVED:
                m.propose(tx.id, verify=False)
            if m.get(tx.id).state == S.APPROVED and m.commit(tx.id).state == S.COMMITTED:
                break
            if m.get(tx.id).state == S.NEEDS_REVISION:
                m.abort(tx.id)
                break
        except Exception as e:   # refusals while the user has something staged, busy locks
            if not isinstance(e, (ValueError, LockTimeout, GitError)):
                raise
            print(type(e).__name__, str(e)[:300], flush=True)
        time.sleep(random.random() / 5)
"""


def test_agents_a_user_and_kills(ws, tmp_path):
    g, dice, stop = ws.git, random.Random(7), tmp_path / "stop"
    write(ws.root, {"shared.txt": "start\n", ".gitignore": "*.cfg\n", "wip.txt": "base\n", "user/0.txt": "0\n"})
    g.run("add", "-A")
    g.run("commit", "-qm", "setup")
    (ws.root / "wip.txt").write_text("stashed\n")
    g.run("stash")
    mine = {"local.cfg": "ignored\n", "notes.txt": "untracked\n"}
    write(ws.root, mine)
    first, stash = g.head(), g.resolve("refs/stash")
    began = time.time()

    def agent(name):
        log = (tmp_path / f"{name}.log").open("a")
        return subprocess.Popen([sys.executable, "-c", AGENT, str(ws.root), name, str(stop)], stdout=log, stderr=log)

    def pace():
        """Slower and slower: a trunk that moves faster than a validation takes, as on a busy machine, lets nobody in."""
        return 1 + max(0, time.time() - began - 35) / 20

    def landings():
        return sum(t.state == TxState.COMMITTED for t in ws.manager.list())

    steady, victim, kills, by_user = [agent("ann"), agent("bob")], agent("vic"), 0, []
    next_kill = time.time() + 5
    try:
        # At least half a minute, and on a busy machine for as long as it takes to have seen enough.
        while time.time() < began + 35 or time.time() < began + 200 and (landings() < 8 or len(by_user) < 8 or kills < 3):
            f = ws.root / f"user/{len(by_user)}.txt"
            f.write_text(f"{len(by_user)} by hand\n")
            r = subprocess.run(["git", "add", str(f)], cwd=ws.root, capture_output=True, text=True)
            if r.returncode == 0:
                time.sleep(dice.random() / 10)
                r = subprocess.run(["git", "commit", "-qm", f"user {len(by_user)}"], cwd=ws.root, capture_output=True, text=True)
            if r.returncode == 0:
                by_user.append(f.relative_to(ws.root).as_posix())
            else:
                assert ".lock" in r.stderr or "cannot lock ref" in r.stderr, r.stderr
            if time.time() > next_kill:
                victim.send_signal(signal.SIGKILL)
                victim.wait()
                kills, victim, next_kill = kills + 1, agent("vic"), time.time() + (4 + 4 * dice.random()) * pace()
            time.sleep((1.5 + 2 * dice.random()) * pace())
    finally:
        stop.touch()
        for p in (*steady, victim):
            try:
                p.wait(60)
            except subprocess.TimeoutExpired:
                p.kill()
    said = "".join(p.read_text() for p in tmp_path.glob("*.log"))
    assert "Traceback" not in said, said[-3000:]
    ws.manager.abort(ws.manager.register("last", "completes what the kills left").id)

    # every commit is the user's own, with one file in it, or exactly what was validated on exactly that parent
    checked = {(v.trunk_head, v.tree): v.id for v in ws.store.all(Validation)}
    landed, seen_user = [], []
    for sha in g.run("rev-list", "--reverse", "--first-parent", f"{first}..main").split():
        parent, tree, subject = g.run("log", "-1", "--format=%P%n%T%n%s", sha).strip().split("\n")
        if subject.startswith("user "):
            [(_, f, _)] = g.changed_files(parent, sha)
            seen_user.append(f)
        else:
            tx = ws.manager.get(checked[parent, tree])
            assert tx.state == TxState.COMMITTED and subject.startswith(tx.title)
            landed.append(tx.id)
    assert seen_user == by_user
    done = [t.id for t in ws.manager.list() if t.state == TxState.COMMITTED]
    assert sorted(landed) == sorted(done)  # nothing twice, nothing claimed that did not land
    left = g.run("status", "--porcelain").split("\n")
    assert [x for x in left if x.strip() and not x.endswith(("notes.txt", f"user/{len(by_user)}.txt"))] == []
    assert {k: (ws.root / k).read_text() for k in mine} == mine and g.resolve("refs/stash") == stash and g.branch() == "main"
    assert not list(Path(ws.root, ".git").rglob("*.lock")) and not list((ws.root / ".helix-state/publish").glob("*"))
    assert not ws.store.all(Pending)
    print(f"\n{len(landed)} transactions and {len(by_user)} commits by hand landed; {kills} kills; "
          f"{said.count('DirtyWorktree')} refusals because of staged work")
    assert len(landed) >= 8 and len(by_user) >= 8 and kills >= 3
