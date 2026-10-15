"""The protocol of ``carry`` alone, with a fault at every step boundary: exception, killed process, moved branch, edits
and Git commands of the user. Git only, no analysis and no tests, so every boundary is affordable."""

import os
import shutil
import signal
import subprocess
from pathlib import Path

import pytest

from helix.core.gitio import Git
from helix.transactions import carry

OLD = {"mod.txt": "one\n", "deep/er/gone.txt": "gone\n", "run.sh": "#!/bin/sh\n", "link": "->mod.txt", "was_dir/a.txt": "a\n",
       "was_file": "f\n", "crlf.txt": "a\nb\n", ".gitattributes": "crlf.txt text eol=crlf\n", "same.txt": "same\n",
       ".gitignore": "*.cfg\n", "ünï 1.txt": "u\n"}
NEW = {**OLD, "mod.txt": "one\ntwo\n", "run.sh": "#!/bin/sh\nexit\n", "link": "->same.txt", "was_dir": "now a file\n",
       "was_file/b.txt": "b\n", "crlf.txt": "a\nb\nc\n", "fresh/dir/new.txt": "new\n", "ünï 1.txt": "ü\n"}
for gone in ("deep/er/gone.txt", "was_dir/a.txt", "was_file"):
    del NEW[gone]


def put(root, files):
    for name in sorted(files):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if files[name].startswith("->"):
            p.symlink_to(files[name][2:])
        else:
            p.write_text(files[name])
    (root / "run.sh").chmod(0o755 if files is NEW else 0o644)


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    root = tmp_path_factory.mktemp("t") / "repo"
    root.mkdir()
    g = Git(root)
    g.run("init", "-q", "-b", "main")
    g.run("config", "user.email", "t@example.com")
    g.run("config", "user.name", "T")
    put(root, NEW)
    g.run("add", "-A")
    tree = g.run("write-tree").strip()
    g.run("rm", "-rqf", ".")
    put(root, OLD)
    g.run("add", "-A")
    g.run("commit", "-qm", "old")
    new = g.run("commit-tree", tree, "-p", "HEAD", "-m", "new").strip()
    g.run("update-ref", "refs/keep/new", new)
    (root / "mine.cfg").write_text("ignored\n")
    (root / ".git/info/exclude").write_text("/.helix-state/\n")  # as the workspace does
    (root / "untracked.txt").write_text("untracked\n")
    return root


@pytest.fixture
def repo(template, tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(template, root, symlinks=True)
    g = Git(root)
    g.run("status")
    subprocess.run(["git", "update-index", "-q", "--refresh"], cwd=root)
    return g


def area(g):
    return g.root / ".helix-state" / "publish"


def go(g, new="refs/keep/new"):
    new = g.resolve(new)
    j, told = carry.carry(g, area(g), kind="publish", tx_id="tx_1", ref="refs/heads/main", old=g.resolve("main"), new=new,
                          tree=g.run("rev-parse", new + "^{tree}").strip(), checkout=str(g.root), message="m")
    carry.forget(j)
    return told


def settle(g):
    return [carry.recover(g, j) + (carry.forget(j),) for j in carry.pending(area(g))]


def files(root):
    out = {}
    for d, dirs, names in os.walk(root):
        rel = Path(d).relative_to(root)
        dirs[:] = [x for x in dirs if x not in (".git", ".helix-state")]
        for n in [*names, *(x for x in dirs if (Path(d) / x).is_symlink())]:
            p = Path(d) / n
            out[str(rel / n)] = ("->" + os.readlink(p),) if p.is_symlink() else (p.read_bytes(), p.stat().st_mode & 0o111 > 0)
        if not dirs and not names and str(rel) != ".":
            out[str(rel) + "/"] = "empty directory"
    return out


def state(g):
    return {"files": files(g.root), "index": g.run("ls-files", "-s"), "refs": g.run("for-each-ref"), "head": g.run("symbolic-ref", "HEAD"),
            "status": g.run("status", "--porcelain", "--", ".", ":!.helix-state")}


def clean_up_is_complete(g):
    assert not list((g.root / ".git").glob("*.lock")) and not list(area(g).glob("*"))


def boundaries(template, tmp):
    """Every step boundary of a real run, as (name, how often it was passed before)."""
    shutil.copytree(template, tmp / "probe", symlinks=True)
    seen, real = [], carry._at
    carry._at = lambda step: seen.append(step)
    try:
        go(Git(tmp / "probe"))
    finally:
        carry._at = real
    return [(s, seen[:i].count(s)) for i, s in enumerate(seen)]


@pytest.fixture(scope="module")
def steps(template, tmp_path_factory):
    out = boundaries(template, tmp_path_factory.mktemp("probe"))
    names = [s for s, _ in out]
    assert names[:5] == ["prepared", "index locked", "head locked", "checked", "set aside"]
    assert [n for n in dict.fromkeys(names)][5:] == ["placed", "index written", "before swap", "swapped", "index installed",
                                                     "unlocked", "forgotten"]
    assert names.count("set aside") == 8 and names.count("placed") == 8
    return out


def when(monkeypatch, step, act):
    """Run ``act`` when ``step`` is reached."""
    count = {}

    def at(name):
        n = count[name] = count.get(name, -1) + 1
        if (name, n) == step:
            act()

    monkeypatch.setattr(carry, "_at", at)


def after(g, before, new):
    """The state after the change: the new commit, checked out, and nothing else touched."""
    now = state(g)
    assert g.resolve("main") == new and now["status"] == before["status"]
    assert now["index"] == g.run("ls-files", "-s") and not g.run("diff-index", "--cached", "main")
    assert {"mine.cfg", "untracked.txt", "same.txt"} <= now["files"].keys()
    assert not any(k.endswith("/") for k in now["files"]), "a directory was left empty"
    return now


def test_everything_moves(repo):
    before, new = state(repo), repo.resolve("refs/keep/new")
    assert go(repo) == []
    now = after(repo, before, new)["files"]
    want = {k: ("->" + v[2:],) if v.startswith("->") else (v.replace("\n", "\r\n").encode() if k == "crlf.txt" else v.encode(),
                                                          k == "run.sh") for k, v in NEW.items()}
    assert {k: v for k, v in now.items() if k in want} == want
    assert set(now) - set(want) == {"mine.cfg", "untracked.txt"}
    clean_up_is_complete(repo)
    assert repo.run("reflog", "-1", "--format=%H %gs").strip() == f"{new} m"
    subprocess.run(["git", "commit", "--allow-empty", "-qm", "next"], cwd=repo.root, check=True)


@pytest.mark.parametrize("part", range(3))
def test_an_exception_at_any_step(template, steps, tmp_path, monkeypatch, part):
    for n, step in list(enumerate(steps))[part::3]:
        g = Git(shutil.copytree(template, tmp_path / str(n), symlinks=True))
        before, new = state(g), g.resolve("refs/keep/new")

        def fail():
            raise KeyboardInterrupt(step[0])

        when(monkeypatch, step, fail)
        with pytest.raises(KeyboardInterrupt):
            go(g)
        monkeypatch.undo()
        if g.resolve("main") == new:
            settle(g)
            after(g, before, new)
        else:
            assert state(g) == before, step  # already, without any recovery
        clean_up_is_complete(g)


def kill_at(g, step, monkeypatch):
    """Run the operation in a child process and kill that at ``step``."""
    pid = os.fork()
    if pid == 0:
        try:
            when(monkeypatch, step, lambda: os.kill(os.getpid(), signal.SIGKILL))
            go(g)
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == -signal.SIGKILL, step


@pytest.mark.parametrize("part", range(4))
def test_a_killed_process_at_any_step(template, steps, tmp_path, monkeypatch, part):
    order = [s for s, _ in steps]
    for n, step in list(enumerate(steps))[part::4]:
        g = Git(shutil.copytree(template, tmp_path / str(n), symlinks=True))
        before, new = state(g), g.resolve("refs/keep/new")
        kill_at(g, step, monkeypatch)
        halfway = order.index("index locked") <= n < order.index("index installed")
        if halfway:  # the user goes on without noticing: Git must not let a mixture be committed
            for cmd in (["commit", "-qam", "x"], ["add", "-A"], ["stash"], ["checkout", "-q", "-b", "other"]):
                r = subprocess.run(["git", *cmd], cwd=g.root, capture_output=True, text=True)
                assert r.returncode and (".lock" in r.stderr or cmd == ["stash"]), (step, cmd, r.stderr)
        done = g.resolve("main") == new
        assert done == (n >= order.index("swapped")), step
        results = settle(g)
        assert all(r[0] == done and not r[1] for r in results), (step, results)
        if done:
            after(g, before, new)
        else:
            assert state(g) == before, step
        clean_up_is_complete(g)
        assert settle(g) == []


@pytest.mark.parametrize("step", [("placed", 4), ("index written", 0), ("swapped", 0)], ids=lambda s: s[0])
@pytest.mark.parametrize("odd", [0, 1])
def test_a_recovery_that_is_killed_as_well(template, steps, tmp_path, monkeypatch, step, odd):
    """Recovery is itself interrupted after each file system call that changes something. The last ones only delete
    what is left in our own directory, so they are skipped."""
    done = step[0] == "swapped"
    for calls in [*range(odd, 44, 2), 1000]:
        g = Git(shutil.copytree(template, tmp_path / str(calls), symlinks=True))
        before, new = state(g), g.resolve("refs/keep/new")
        kill_at(g, step, monkeypatch)
        pid = os.fork()
        if pid == 0:
            left = [calls]

            def counted(real):
                def call(*a, **k):
                    if left[0] == 0:
                        os.kill(os.getpid(), signal.SIGKILL)
                    left[0] -= 1
                    return real(*a, **k)
                return call

            for name in ("rename", "link", "unlink", "symlink", "rmdir"):
                setattr(os, name, counted(getattr(os, name)))
            settle(g)
            os._exit(0)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        settle(g)
        if done:
            after(g, before, new)
        else:
            assert state(g) == before, (step, calls)
        clean_up_is_complete(g)
        if code == 0:
            break
    assert code == 0


@pytest.mark.parametrize("part", range(2))
def test_the_branch_moves_at_any_step(template, steps, tmp_path, monkeypatch, part):
    """From another worktree or a push, which no lock of this checkout prevents."""
    order = [s for s, _ in steps]
    for n, step in list(enumerate(steps))[part::2]:
        g = Git(shutil.copytree(template, tmp_path / str(n), symlinks=True))
        before, new = state(g), g.resolve("refs/keep/new")
        other = tmp_path / f"{n}-other"
        g.run("worktree", "add", "-q", "--detach", str(other))
        theirs = g.run("commit-tree", "main^{tree}", "-p", "main", "-m", "theirs").strip()
        moved = []

        def move():
            r = subprocess.run(["git", "update-ref", "refs/heads/main", theirs, g.resolve("main")], cwd=other, capture_output=True)
            moved.append(r.returncode)

        when(monkeypatch, step, move)
        if n < order.index("swapped"):
            with pytest.raises(carry.Moved):
                go(g)
            assert moved == [0] and g.resolve("main") == theirs, step
            now = state(g)
            assert (now["files"], now["index"], now["status"]) == (before["files"], before["index"], before["status"]), step
        else:
            go(g)
            assert g.resolve("main") == theirs and new in g.run("reflog", "main", "--format=%H"), step
            assert not g.run("diff-index", "--cached", new), step
        monkeypatch.undo()
        clean_up_is_complete(g)


# what is saved -> how the published change treats the file
EDITED = ["mod.txt", "deep/er/gone.txt", "was_file", "fresh/dir/new.txt", "same.txt", "crlf.txt", "was_dir/new.txt", "elsewhere.txt"]


def save(root, name, atomic):
    """As editors do. What makes no sense any more (its directory became a file) fails for them, too."""
    p, text = root / name, f"PRECIOUS {name}\n"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        if atomic:
            tmp = p.with_name(p.name + ".tmp~")
            tmp.write_text(text)
            os.replace(tmp, p)
        else:
            p.write_text(text)
        return text
    except OSError:
        tmp = p.with_name(p.name + ".tmp~")
        if p.parent.is_dir() and tmp.exists():
            tmp.unlink()
        return None


@pytest.mark.parametrize("name", EDITED)
def test_an_edit_at_any_step_survives(template, steps, tmp_path, monkeypatch, name):
    chosen = [s for s in steps if s[1] in (0, 2, 5, 8)]
    for n, step in enumerate(chosen):
        for atomic in (False, True):
            g = Git(shutil.copytree(template, tmp_path / f"{n}{atomic}", symlinks=True))
            old, new = g.resolve("main"), g.resolve("refs/keep/new")
            texts, told, error = [], [], ""
            when(monkeypatch, step, lambda: texts.append(save(g.root, name, atomic)))
            try:
                told = go(g)
            except ValueError as e:
                error = str(e)
            monkeypatch.undo()
            where = (name, step, atomic, told, error)
            clean_up_is_complete(g)
            assert g.resolve("main") == (old if error else new), where
            assert not g.run("diff-index", "--cached", "main"), where  # and nothing was staged
            for text in filter(None, texts):
                here = g.root / name
                if here.is_file() and here.read_text() == text:
                    continue
                kept = [p for p in (g.root / ".helix-state" / "kept").rglob("*") if p.is_file() and p.read_text() == text]
                assert kept and any("kept" in t for t in [*told, error]), where
            # apart from that one file, everything is either all old or all new
            rest = [x[3:] for x in g.run("status", "--porcelain", "-uall", "--", ".", ":!.helix-state").splitlines()]
            assert set(rest) <= {name, "untracked.txt"}, where


@pytest.mark.parametrize("cmd", [["commit", "--allow-empty", "-qm", "u"], ["switch", "-qc", "feature"], ["add", "-A"],
                                 ["reset", "-q", "--soft", "HEAD"], ["stash", "-uq"]], ids=lambda c: c[0])
def test_git_commands_at_any_step(template, steps, tmp_path, monkeypatch, cmd):
    """Whatever the user runs either fails without effect or works, and nothing of ours ends up in it."""
    for n, step in enumerate(s for s in steps if s[1] == 0):
        g = Git(shutil.copytree(template, tmp_path / str(n), symlinks=True))
        old, new = g.resolve("main"), g.resolve("refs/keep/new")
        ran, error = [], None
        when(monkeypatch, step, lambda: ran.append(subprocess.run(["git", *cmd], cwd=g.root, capture_output=True, text=True)))
        try:
            go(g)
        except ValueError as e:
            error = e
        monkeypatch.undo()
        where = (step, ran[0].returncode, ran[0].stderr, error)
        main = g.resolve("main")
        history = g.run("log", "--format=%H", "main").split()
        assert old in history and (new in history) == (error is None), where
        if error:
            assert g.run("rev-parse", f"{main}^{{tree}}") == g.run("rev-parse", f"{old}^{{tree}}"), where
        if cmd[0] == "switch" and ran[0].returncode == 0:
            assert g.resolve("feature") in (old, new)
        # nothing tracked differs, except what "add -A" staged on purpose
        ours = [x for x in g.run("status", "--porcelain", "-uno", "--no-renames").splitlines() if x[3:] in {*OLD, *NEW}]
        assert not ours, where
        clean_up_is_complete(g)


def test_what_the_user_has_is_never_overwritten(repo):
    old = repo.resolve("main")

    def refused(match):
        before = state(repo)
        with pytest.raises(ValueError, match=match):
            go(repo)
        assert state(repo) == before and repo.resolve("main") == old
        clean_up_is_complete(repo)

    (repo.root / "fresh/dir").mkdir(parents=True)
    (repo.root / "fresh/dir/new.txt").write_text("mine\n")
    refused("fresh/dir/new.txt.*would be overwritten")
    (repo.root / ".git/info/exclude").write_text("/.helix-state/\n/fresh\n")  # the same if Git ignores it
    refused("would be overwritten")
    shutil.rmtree(repo.root / "fresh")
    (repo.root / "fresh").symlink_to("/tmp")
    refused("would be overwritten")
    (repo.root / "fresh").unlink()
    (repo.root / "was_dir/mine.txt").write_text("in a directory that becomes a file\n")
    refused("was_dir.*would be overwritten")
    (repo.root / "was_dir/mine.txt").unlink()
    (repo.root / "same.txt").write_text("edited\n")
    refused("uncommitted changes .same.txt")
    repo.run("add", "same.txt")
    refused("uncommitted changes .same.txt")
    repo.run("reset", "-q", "--hard")
    repo.run("update-index", "--assume-unchanged", "mod.txt")
    (repo.root / "mod.txt").write_text("a local setting that Git was told not to look at\n")
    refused("assume-unchanged")
    repo.run("update-index", "--no-assume-unchanged", "mod.txt")
    repo.run("checkout", "mod.txt")
    assert go(repo) == []


def test_operations_in_progress(repo, monkeypatch):
    monkeypatch.setattr(carry, "LOCK_WAIT", 0.1)
    run = lambda *a: subprocess.run(["git", *a], cwd=repo.root, capture_output=True, text=True, check=True)  # noqa: E731
    (repo.root / ".git/index.lock").write_text("theirs")
    with pytest.raises(carry.Refused, match="index.lock exists"):
        go(repo)
    assert (repo.root / ".git/index.lock").read_text() == "theirs"
    (repo.root / ".git/index.lock").unlink()

    run("switch", "-qc", "side")
    run("commit", "--allow-empty", "-qm", "side")
    run("switch", "-q", "main")
    run("commit", "--allow-empty", "-qm", "here")
    run("merge", "--no-commit", "--no-ff", "side")  # clean, and still a merge that has to be concluded
    with pytest.raises(ValueError, match="a merge is in progress"):
        carry.inspect(str(repo.root), "refs/heads/main", repo.resolve("main"))
    run("merge", "--abort")
    assert carry.rewriting(repo, "main") is None
    run("bisect", "start")
    assert "bisect" in carry.rewriting(repo, "main")
    run("bisect", "reset")
    env = {**os.environ, "GIT_SEQUENCE_EDITOR": "echo break >"}
    subprocess.run(["git", "rebase", "-i", "HEAD~1"], cwd=repo.root, env=env, capture_output=True)
    assert "being rebased" in carry.rewriting(repo, "main")
    run("rebase", "--abort")
    assert carry.rewriting(repo, "main") is None


def test_locks_deleted_by_hand(template, tmp_path, monkeypatch):
    """Git's advice for a stale lock is to delete it. What the user does then stays theirs."""
    def prepare(name, step):
        g = Git(shutil.copytree(template, tmp_path / name, symlinks=True))
        kill_at(g, step, monkeypatch)
        for f in ("index.lock", "HEAD.lock"):
            (g.root / ".git" / f).unlink()
        return g, g.resolve("refs/keep/new")

    g, _ = prepare("nothing else", ("index written", 0))
    [(done, told, _)] = settle(g)
    assert not done and not told and not g.run("status", "--porcelain", "-uno")

    g, _ = prepare("edited ours", ("index written", 0))
    (g.root / "fresh/dir/new.txt").write_text("based on the new one\n")
    (g.root / "mod.txt").write_text("mine\n")
    [(done, told, _)] = settle(g)
    assert not done and "fresh/dir/new.txt" in told[0] and "mod.txt" in told[0]
    assert (g.root / "fresh/dir/new.txt").read_text() == "based on the new one\n" and (g.root / "mod.txt").read_text() == "mine\n"
    assert (g.root / "was_dir/a.txt").exists()

    g, _ = prepare("committed ours", ("index written", 0))
    g.run("add", "-A")
    g.run("commit", "-qm", "swept up")
    [(done, told, _)] = settle(g)
    assert not done and "already contains" in told[0] and g.resolve("main")[:12] in told[0]
    assert not g.run("status", "--porcelain", "-uno")

    g, new = prepare("after the swap", ("swapped", 0))
    assert "D  fresh/dir/new.txt" in g.run("status", "--porcelain", "-uno")  # the next commit would revert it
    [(done, told, _)] = settle(g)
    assert done and not told and not g.run("status", "--porcelain", "-uno") and g.resolve("main") == new


def test_a_checkout_that_appears_during_the_swap(repo, monkeypatch):
    """The branch was not checked out when we looked, and the user switches to it."""
    repo.run("switch", "-qc", "elsewhere")
    new = repo.resolve("refs/keep/new")
    tree = repo.run("rev-parse", new + "^{tree}").strip()

    def publish():
        j, told = carry.carry(repo, area(repo), kind="publish", tx_id="tx_1", ref="refs/heads/main", old=repo.resolve("main"),
                              new=new, tree=tree, checkout=None)
        carry.forget(j)
        return told

    when(monkeypatch, ("before swap", 0), lambda: repo.run("switch", "-q", "main"))
    assert publish() == []
    monkeypatch.undo()
    assert repo.branch() == "main" and repo.head() == new
    assert not repo.run("status", "--porcelain", "-uno") and (repo.root / "fresh/dir/new.txt").exists()
    clean_up_is_complete(repo)
