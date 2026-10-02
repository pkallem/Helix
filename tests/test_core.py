import threading

import pytest

from helix.core.gitio import Git, GitError
from helix.core.models import Transaction
from helix.core.store import Store


@pytest.fixture
def repo(tmp_path):
    g = Git(tmp_path)
    g.run("init", "-q", "-b", "main")
    g.run("config", "user.email", "t@example.com")
    g.run("config", "user.name", "T")
    (tmp_path / "a b.py").write_text("x = 1\n" * 20)
    g.run("add", ".")
    g.run("commit", "-qm", "one")
    g.run("mv", "a b.py", "é.py")
    (tmp_path / "n.py").write_text("y = 2\n")
    g.run("add", ".")
    g.run("commit", "-qm", "two")
    return g


def test_log_tree_and_blobs(repo):
    new, old = repo.log()
    assert (new.subject, old.subject) == ("two", "one")
    assert ("R", "é.py", "a b.py") in new.files and ("A", "n.py", None) in new.files
    assert old.files == [("A", "a b.py", None)]
    tree = repo.ls_tree("HEAD")
    assert repo.read_blobs(list(tree.values()))[tree["n.py"]] == b"y = 2\n"
    assert repo.changed_files(old.sha, new.sha) and set(repo.changed_files(old.sha, new.sha)) == set(new.files)


def test_rejects_option_like_refs(repo):
    for bad in ("--output=x", "", "a b", "-h"):
        with pytest.raises(GitError):
            repo.resolve(bad)


def test_patch_conflict_reports_files(repo, tmp_path_factory):
    wt = tmp_path_factory.mktemp("w") / "wt"
    base = repo.head()
    (repo.root / "n.py").write_text("y = 3\n")
    patch = repo.diff(base)
    repo.worktree_add(wt, base)
    assert repo.apply_patch(patch, wt) == []
    assert (wt / "n.py").read_text() == "y = 3\n"
    repo.run("reset", "-q", "--hard", cwd=wt)
    (wt / "n.py").write_text("y = 4\n")
    repo.run("commit", "-qam", "other", cwd=wt)
    assert repo.apply_patch(patch, wt) == ["n.py"]
    repo.worktree_remove(wt)
    assert not wt.exists()


def test_store_roundtrip_rollback_and_threads(tmp_path):
    s = Store(tmp_path / "x" / "g.db")
    t = Transaction(agent_id="a", title="t", base_commit="c")
    s.put(t)
    assert s.get(Transaction, t.id) == t
    with pytest.raises(ValueError), s.atomic():
        s.delete(Transaction, t.id)
        raise ValueError
    assert s.get(Transaction, t.id)
    ts = [threading.Thread(target=lambda i=i: s.emit("e", str(i), n=i)) for i in range(20)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert s.last_seq() == 20 and Store().last_seq() == 0
    assert len(s.events()) == 20 and len({e.seq for e in s.events(after=5)}) == 15


def test_removing_a_worktree_leaves_others_registered(repo, tmp_path_factory):
    """A user's worktree can be out of reach for a while, for example on an unmounted disk."""
    import shutil

    d = tmp_path_factory.mktemp("w")
    for name in ("mine", "users", "gone"):
        repo.worktree_add(d / name, repo.head())
    (d / "users").rename(d / "unmounted")
    shutil.rmtree(d / "gone")
    repo.worktree_remove(d / "gone")
    repo.worktree_remove(d / "mine")
    (d / "unmounted").rename(d / "users")
    known = repo.run("worktree", "list", "--porcelain")
    assert str((d / "users").resolve()) in known
    assert "/mine" not in known and "/gone" not in known
    assert Git(d / "users").head() == repo.head()


def test_show_keeps_only_content_that_cannot_change(repo, monkeypatch):
    calls = []
    run = Git.run_bytes
    monkeypatch.setattr(Git, "run_bytes", lambda self, *a, **k: calls.append(a) or run(self, *a, **k))
    sha = repo.head()
    calls.clear()
    assert repo.show(sha, "n.py") == repo.show(sha, "n.py") == b"y = 2\n"
    assert len(calls) == 1
    assert repo.show("main", "n.py") == b"y = 2\n"
    (repo.root / "n.py").write_text("y = 3\n")
    repo.run("commit", "-qam", "three")
    assert repo.show("main", "n.py") == repo.show("HEAD", "n.py") == b"y = 3\n"
    assert repo.show(sha, "n.py") == b"y = 2\n"
    for _ in range(2):  # a failure is not remembered
        calls.clear()
        with pytest.raises(GitError):
            repo.show(sha, "missing.py")
        assert len(calls) == 1


def test_show_forgets_the_oldest_when_full(repo, monkeypatch):
    monkeypatch.setattr("helix.core.gitio._KEEP_BYTES", 80)
    for i in range(20):
        (repo.root / f"f{i}.py").write_text(f"{i:08d}\n")
    repo.run("add", ".")
    repo.run("commit", "-qm", "many")
    sha = repo.head()
    for i in range(20):
        assert repo.show(sha, f"f{i}.py") == f"{i:08d}\n".encode()
    assert repo._shown_bytes == sum(map(len, repo._shown.values())) <= 80
    assert (sha, "f19.py") in repo._shown and (sha, "f0.py") not in repo._shown
