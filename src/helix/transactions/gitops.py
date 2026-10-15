"""The Git side of transactions: worktrees, checkpoints, merges, integration and cross-process locks.

How a branch and its checkout move together is in ``carry``.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..core.gitio import Git, GitError
from .carry import _git, _names, checkouts_of, contains, gitdir, in_progress, inspect, rewriting  # noqa: F401 - the manager uses contains
from .states import DirtyWorktree

STATE_DIR = ".helix-state"
TRAILER = "Helix-Transaction"
_BOT = ["-c", "user.name=Helix", "-c", "user.email=helix@localhost"]
# Never part of a change, whatever the repository's ignore files say.
_JUNK = [":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.pyc", ":(exclude,glob)**/.pytest_cache/**",
         ":(exclude,glob)**/.hypothesis/**", f":(exclude,top){STATE_DIR}"]


class LockTimeout(ValueError):
    pass


@contextmanager
def file_lock(path: Path, timeout: float) -> Iterator[int]:
    """Exclusive between processes and threads. The kernel drops it when the holder dies, and with it every child
    that was given the descriptor."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise LockTimeout(f"another process holds {path.name}; try again") from None
                time.sleep(0.05)
        yield fd
    finally:
        os.close(fd)


def exclude_state_dir(git: Git) -> None:
    """Hide our directory through .git/info/exclude; the user's .gitignore is not ours to edit."""
    path = git.root / git.run("rev-parse", "--git-path", "info/exclude").strip()
    text = path.read_text() if path.is_file() else ""
    if f"/{STATE_DIR}/" not in text.splitlines():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(("" if not text or text.endswith("\n") else "\n") + f"/{STATE_DIR}/\n")


def branch_sha(git: Git, branch: str) -> str:
    try:
        return git.resolve(f"refs/heads/{branch}")
    except GitError:
        raise ValueError(f"there is no branch '{branch}' any more, and the open transactions are meant for it. Bring it back "
                         f"with 'git branch {branch} <commit>', or commit to another one with target_branch") from None


def merge_base(git: Git, a: str, b: str) -> str | None:
    try:
        return git.merge_base(a, b) or None
    except GitError:
        return None  # unrelated histories


def _one_line(text: str) -> str:
    return re.sub(r"[\s<>\x00-\x1f]+", " ", text).strip() or "unnamed"


MARKERS = re.compile(rb"^<{7} .*^>{7} ", re.MULTILINE | re.DOTALL)


def conflict_entries(git: Git, tree: str, files: list[str]) -> dict[str, str]:
    """What a merge left in each conflicted file: "text" if the file has markers, otherwise the one side that Git
    kept as "mode sha", or "" if there is no file. Nothing in such a file shows that a decision is open."""
    out = {}
    for f in files:
        line = git.run("ls-tree", "-z", tree, "--", f":(literal){f}").split("\0")[0]
        mode, kind, sha = line.split("\t")[0].split() if line else ("", "", "")
        text = kind == "blob" and MARKERS.search(git.run_bytes("cat-file", "blob", sha))
        out[f] = "text" if text else f"{mode} {sha}".strip()
    return out


def unmerged_records(git: Git, base: str, ours: str, theirs: str, files: list[str]) -> str:
    """Index records that leave ``files`` unmerged, so that the agent sees a conflict where Git users expect it and can
    settle it with ``git add`` or ``git rm``."""
    out = ""
    for f in files:
        stages = ""
        for n, commit in ((1, base), (2, ours), (3, theirs)):
            line = git.run("ls-tree", "-z", commit, "--", f":(literal){f}").split("\0")[0]
            if line and line.split()[1] == "blob":
                mode, _, sha = line.split("\t")[0].split()
                stages += f"{mode} {sha} {n}\t{f}\0"
        if stages:
            out += f"0 {'0' * len(base)}\t{f}\0{stages}"
    return out


def unresolved(git: Git, worktree: str, entries: dict[str, str]) -> list[str]:
    """Which conflicts are still open. A file with markers: as long as it has them. One without: as long as it is
    what Git left there, unless the agent settled it with ``git add`` or ``git rm``."""
    raw = git.run("ls-files", "-u", "-z", cwd=worktree).split("\0")
    open_ = {r.split("\t", 1)[1] for r in raw if r}
    out = {p for p in open_ if p not in entries}  # from a merge that the agent started itself
    for name, entry in entries.items():
        p = Path(worktree) / name
        plain = p.is_file() and not p.is_symlink()
        if plain and MARKERS.search(p.read_bytes()):
            out.add(name)
        elif entry != "text" and name in open_:
            mode, _, sha = entry.partition(" ")
            if not entry:
                same = not os.path.lexists(p)
            elif mode == "120000":
                same = p.is_symlink() and git.run("hash-object", "--stdin", input=os.fsencode(os.readlink(p))).strip() == sha
            else:
                same = plain and git.run("hash-object", "--", name, cwd=worktree).strip() == sha
            if same:
                out.add(name)
    return sorted(out)


def is_clean(git: Git, path: str | Path, untracked: bool = False) -> bool:
    args = ["status", "--porcelain", f"--untracked-files={'normal' if untracked else 'no'}"]
    return not git.run(*args, "--", ".", *_JUNK, cwd=path).strip()


def checkpoint(git: Git, worktree: str, agent: str, message: str, branch: str | None) -> str:
    """Commit everything in a transaction's worktree so that what is verified is what gets integrated."""
    if not Path(worktree).is_dir():
        raise ValueError(f"the worktree is gone: {worktree}")
    on = git.run("symbolic-ref", "-q", "--short", "HEAD", check=False, cwd=worktree).strip()
    if on and on != branch:
        raise ValueError(f"{worktree} is on branch '{on}', which is not this transaction's, and would be changed. Run "
                         "'git switch --detach' there to go on with the same files")
    if (what := in_progress(worktree)) and what != "merge":
        raise ValueError(f"a {what} is in progress in {worktree}. Finish or abort it, then try again")
    git.run("add", "-A", "--", ".", *_JUNK, cwd=worktree)
    if git.run("diff", "--cached", "--name-only", cwd=worktree).strip():
        git.run(*_BOT, "-c", f"author.name={_one_line(agent)}", "-c", "author.email=agent@localhost",
                "commit", "-q", "--no-verify", "-m", _one_line(message), cwd=worktree)
    return git.run("rev-parse", "HEAD", cwd=worktree).strip()


def merge_tree(git: Git, ours: str, theirs: str) -> tuple[str, list[str]]:
    """Three-way merge without touching any checkout: (tree, conflicted files).

    This is the verifier's merge, so the tree is the tested one, and merge drivers from the user's
    configuration never run on content that an agent controls.
    """
    from ..verify import merge_commits

    tree, conflicts = merge_commits(git.root, ours, theirs)
    return tree, sorted(set(conflicts))


def tests_required(git: Git, trunk: str) -> bool:
    """``require_tests: true`` in .helix.yml, as committed on the trunk: a transaction cannot lift the
    rule for itself. An unreadable file counts as requiring them."""
    if ".helix.yml" not in git.run("ls-tree", "--name-only", trunk, "--", ".helix.yml"):
        return False
    try:
        data = yaml.safe_load(git.show(trunk, ".helix.yml")) or {}
        return data.get("require_tests", False) is not False
    except (yaml.YAMLError, AttributeError, UnicodeDecodeError, RecursionError):
        return True


def require_clean(git: Git, branch: str) -> str | None:
    """The checkout that has to follow when ``branch`` moves; None if there is none. Refuses if it could not."""
    if why := rewriting(git, branch):
        raise DirtyWorktree(f"{why}; nothing was changed")
    paths = checkouts_of(git, branch)
    if len(paths) > 1:
        raise DirtyWorktree(f"'{branch}' is checked out in several places ({', '.join(paths)}); nothing was changed")
    for p in paths:
        inspect(p, f"refs/heads/{branch}", branch_sha(git, branch))
    return paths[0] if paths else None


def replay(git: Git, trunk: str, head: str, base: str) -> tuple[str, list[str]]:
    """Merge only what changed between ``base`` and ``head`` into ``trunk``: (tree, conflicted files).

    An ordinary merge does that if ``base`` is where the two part. If the trunk was rewritten, it would also bring
    back commits that somebody took off the trunk, so the three trees get a history that says what is meant.
    """
    if merge_base(git, trunk, head) == base:
        return merge_tree(git, trunk, head)

    def commit(of: str, *parent: str) -> str:
        return git.run(*_BOT, "commit-tree", f"{of}^{{tree}}", *(x for p in parent for x in ("-p", p)), "-m", "replay").strip()

    start = commit(base)
    return merge_tree(git, commit(trunk, start), commit(head, start))


def publication(git: Git, trunk: str, tx_id: str, title: str, objective: str, agent: str, tree: str) -> str:
    """The commit that puts ``tree`` on top of ``trunk``. No branch points to it yet."""
    body = "\n\n".join(t for t in (objective.strip(), f"{TRAILER}: {tx_id}\nHelix-Agent: {_one_line(agent)}") if t)
    return git.run(*_BOT, "-c", f"author.name={_one_line(agent)}", "-c", "author.email=agent@localhost",
                   "commit-tree", tree, "-p", trunk, "-m", _one_line(title), "-m", body).strip()


def integrated_as(git: Git, branch: str, trunk: str, tree: str, tx_id: str) -> str | None:
    """The commit that published this approval, if a process got that far and nobody recorded it.

    A trailer alone would not do, since anyone can write one: it has to be this tree on top of this commit."""
    if not (trunk and tree):
        return None
    out = git.run("log", "--format=%H %T %P", "-F", f"--grep={TRAILER}: {tx_id}", f"{trunk}..refs/heads/{branch}", "--",
                  check=False)
    return next((x.split()[0] for x in out.splitlines() if x.split()[1:] == [tree, trunk]), None)


def back_up(git: Git, tx_id: str, sha: str) -> str:
    """Keep a commit reachable. Returns the ref, an existing one if the same content on the same parents is there already
    (a repeated attempt makes a new commit of it, which differs only in its time)."""
    space = f"refs/helix/backup/{tx_id}/"
    have = {}
    for line in git.run("for-each-ref", "--format=%(refname) %(tree) %(parent)", space).splitlines():
        ref, what = line.split(" ", 1)
        have[what.strip()] = ref
    what = git.run("log", "-1", "--format=%T %P", sha).strip()
    if what in have:
        return have[what]
    n = max((int(r.rsplit("/", 1)[1]) for r in have.values()), default=0) + 1
    git.run("update-ref", f"{space}{n}", sha, "0" * len(sha))  # fails rather than replace one
    return f"{space}{n}"


def _content_of(git: Git, path: Path, head: str, index: Path) -> str:
    """The tree of everything in a directory that is no worktree any more."""
    at = f"--git-dir={(git.root / git.run('rev-parse', '--git-common-dir').strip()).resolve()}"
    index.unlink(missing_ok=True)
    try:
        _git(path, at, f"--work-tree={path}", "read-tree", head, index=index)
        _git(path, at, f"--work-tree={path}", "add", "-A", "--", ".", *_JUNK, index=index)
        return _git(path, at, f"--work-tree={path}", "write-tree", index=index).decode().strip()
    finally:
        index.unlink(missing_ok=True)


_CACHES = re.compile(r"(^|/)(__pycache__|\.pytest_cache|\.hypothesis|\.mypy_cache|\.ruff_cache|node_modules|\.?venv|\.DS_Store)/?$"
                     r"|\.pyc$")


def undo_add(git: Git, worktree: str, branch: str) -> None:
    """Remove a worktree that was only just made and that nobody knows of."""
    git.run("worktree", "remove", "--force", worktree, check=False)
    git.run("update-ref", "-d", f"refs/heads/{branch}", check=False)


@dataclass
class Retired:
    trash: str = ""  # where the directory is now
    head: str = ""
    tree: str = ""  # what was in it, without ignored files
    kept: str = ""  # the ref that has whatever is not in the known content
    ignored: list[str] = field(default_factory=list)


def retire(git: Git, state: Path, tx_id: str, worktree: str | None, branch: str | None, known: str) -> Retired:
    """Take a worktree out of service without losing what was saved in it at the last moment.

    It is renamed first, so nobody can write to it by its old path, and looked at afterwards. Whatever differs from the
    tree ``known`` goes into a backup ref. The files stay in the trash for a while, because a program whose working
    directory this is can still write there; ``purge`` looks once more. Can be repeated.
    """
    out, trash = Retired(), state / "trash" / tx_id
    if worktree and Path(worktree).is_dir() and not trash.exists():
        trash.parent.mkdir(parents=True, exist_ok=True)
        os.rename(worktree, trash)
    tip = git.run("rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}", check=False).strip() if branch else ""
    head = tip
    if trash.is_dir():
        link = trash / ".git"
        if link.is_file() and Path(link.read_text().removeprefix("gitdir:").strip()).is_dir():
            head = _git(trash, "rev-parse", "HEAD").decode().strip()
            admin = gitdir(trash)
        else:
            admin = None
        out.trash, out.head = str(trash), head or git.head()
        out.tree = _content_of(git, trash, out.head, state / f"{tx_id}.index")
        listed = _names(_git(trash, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z")) if admin else []
        out.ignored = [p for p in listed if not _CACHES.search(p)]
        if out.tree != known:
            sha = git.run(*_BOT, "commit-tree", out.tree, "-p", out.head, "-m", f"what {tx_id} left in its worktree").strip()
            out.kept = back_up(git, tx_id, sha)
        # Only our own entry: "git worktree prune" would also drop the user's, such as one on a disk that is not mounted.
        if admin and admin.parent.name == "worktrees" and (admin / "gitdir").is_file():
            shutil.rmtree(admin)
    if branch and branch.startswith("rg/") and tip:
        if (tip != head or not out.trash) and git.run("rev-parse", f"{tip}^{{tree}}").strip() != known:
            ref = back_up(git, tx_id, tip)
            out.kept = out.kept or ref
        git.run("update-ref", "-d", f"refs/heads/{branch}", tip, check=False)  # not if it moved
    return out


def purge(git: Git, state: Path, tx_id: str, head: str, tree: str) -> str:
    """Delete a retired worktree. Returns the ref that keeps what was written to it since."""
    trash, kept = state / "trash" / tx_id, ""
    if trash.is_dir():
        now = _content_of(git, trash, head, state / f"{tx_id}.index")
        if now != tree:
            kept = back_up(git, tx_id, git.run(*_BOT, "commit-tree", now, "-p", head, "-m",
                                               f"written to the worktree of {tx_id} after it was closed").strip())
        shutil.rmtree(trash, ignore_errors=True)
    return kept
