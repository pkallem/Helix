"""Move a branch, and the checkout that is on it, from one commit to another without losing anybody's work.

Publishing (the user's checkout) and rebasing (an agent's worktree) are the same operation: a ref goes from
``old`` to ``new`` and the files go from the tree of ``old`` to ``tree``. No order of these two steps is safe by
itself. Ref first, and the user's next commit reverts the change. Files first, and it contains the change under
the user's name. So both happen inside Git's own locks, and a journal says how to go back or forward.

Protocol
--------
1. *Prepare*, touching nothing outside our directory: write the new files to ``stage/``, build the new index, and
   write ``plan.json``. Whatever needs much disk space happens here.
2. *Lock*: hard-link our files to ``index.lock`` and ``HEAD.lock``. Git commands that would commit, stage, switch or
   reset now refuse to start. Look at everything again: branch, ref, index, files, operations in progress.
3. *Files*: rename each old file to ``aside/`` and only then check that it is the one we looked at. Link each new
   file into place, which fails if anything is there.
4. Write the finished index into ``index.lock``.
5. *Swap*: ``update-ref ref new old``. **This is the one commit point.**
6. Rename ``index.lock`` to ``index``, release ``HEAD.lock``. The caller records the result, then ``forget``.

Before 5 every failure is undone, after 5 every failure is finished; the ref alone says which. A killed process
leaves its locks behind, which keeps the half-way state from being committed until ``recover`` has run.

Invariants
----------
- I1 No file is overwritten or deleted unless it has just been verified to be a version that Git has. Files are
  moved by rename and link, so an edit made at any moment survives: in place, or in ``kept/``, and it is reported.
- I2 The ref changes only from ``old`` to ``new``, by compare-and-swap, and by name, whatever HEAD says by then.
- I3 The index is replaced only after the swap. Until then nothing of ours is staged.
- I4 A directory without ``plan.json`` holds nothing of anybody's; one with it can be completed by ``recover``.
- I5 A lock is removed only if it is our file (same inode).

Not covered: a program that keeps an old file open and writes to it after step 6; someone who deletes the locks
by hand and commits before ``recover`` (reported, not repaired); a branch that is being switched to in the
microseconds around a swap while it was not checked out; power loss (the journal is synced, Git's refs may not be).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..core.gitio import _SAFE, Git, GitError
from .states import DirtyWorktree

LOCK_WAIT = 3.0  # editors and prompts run short Git commands all the time
_JUNK = re.compile(r"(^|/)(__pycache__|\.pytest_cache|\.hypothesis)/|\.pyc$|^\.helix-state(/|$)")
_BUSY = {"MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick", "REVERT_HEAD": "revert", "rebase-merge": "rebase",
         "rebase-apply": "rebase or am", "BISECT_LOG": "bisect", "sequencer": "cherry-pick or revert"}


def _at(step: str) -> None:
    """Every step boundary passes here. Tests replace it to raise, kill the process or interfere."""


class Refused(ValueError):
    """It could not be done safely. Everything is as it was."""


class Edited(Refused):
    """Somebody's file is where we would have to write."""


class Moved(Refused):
    """The ref, or the checkout, is no longer where it was."""


@dataclass
class Journal:
    dir: str
    kind: str  # publish | rebase | follow
    tx_id: str
    ref: str  # refs/heads/..., or HEAD for a detached worktree
    old: str
    new: str
    tree: str  # what the files become; for a rebase with changes this is not the tree of ``new``
    checkout: str | None = None
    gitdir: str = ""
    swap: bool = True  # False: the ref is there already, only the checkout has to follow
    whole: bool = True  # refuse on any uncommitted change, not only in files that have to be replaced
    message: str = ""
    unmerged: str = ""  # ``update-index --index-info`` records for paths that stay in conflict
    paths: dict[str, list[str | None]] = field(default_factory=dict)  # path -> [old, new], each "mode sha" or None
    seen: dict[str, list[int]] = field(default_factory=dict)  # the old files as they were found
    made: dict[str, list[int]] = field(default_factory=dict)  # the staged new files
    dirs: list[str] = field(default_factory=list)  # directories that did not exist, outermost first
    data: dict = field(default_factory=dict)  # for the caller

    @property
    def top(self) -> Path:
        return Path(self.dir)

    @property
    def start(self) -> str:
        """The commit HEAD is at before anything happens."""
        return self.old if self.swap else self.new

    @property
    def name(self) -> str:
        return self.ref.removeprefix("refs/heads/")


def _git(cwd, *args: str, index: Path | None = None, input: bytes | None = None, keep: tuple[int, ...] = (),
         ok: tuple[int, ...] = (0,)) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    p = subprocess.run(["git", *_SAFE, "-c", "core.splitIndex=false", *args], cwd=str(cwd), env=env, input=input,
                       capture_output=True, pass_fds=keep)
    if p.returncode not in ok:
        raise GitError(f"git {' '.join(args[:3])}: {p.stderr.decode(errors='replace').strip()[-400:]}")
    return p.stdout


def _names(raw: bytes) -> list[str]:
    return [os.fsdecode(x) for x in raw.split(b"\0") if x]


def _print(path: Path) -> list[int] | None:
    """What identifies a file and its content without reading it."""
    try:
        s = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return [s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns]


def _some(items: Iterable[str]) -> str:
    items = list(items)
    return ", ".join(items[:5]) + (f" and {len(items) - 5} more" if len(items) > 5 else "")


# ---------------------------------------------------------------------------- looking


def gitdir(checkout) -> Path:
    return Path(os.fsdecode(_git(checkout, "rev-parse", "--absolute-git-dir")).rstrip("\n"))


def commondir(git: Git) -> Path:
    return (git.root / git.run("rev-parse", "--git-common-dir").rstrip("\n")).resolve()


def in_progress(checkout) -> str | None:
    """The unfinished operation in this checkout."""
    at = gitdir(checkout)
    return next((what for name, what in _BUSY.items() if (at / name).exists()), None)


def rewriting(git: Git, branch: str) -> str | None:
    """Why nobody else may move ``branch`` now. Git counts it as not checked out while it is being rebased."""
    common, ref = commondir(git), f"refs/heads/{branch}"

    def lines(p: Path) -> list[str]:
        try:
            return p.read_text(errors="replace").split("\n")
        except OSError:
            return []

    for at in (common, *sorted((common / "worktrees").glob("*"))):
        if any(ref in lines(at / d / n) for d, n in (("rebase-merge", "head-name"), ("rebase-apply", "head-name"),
                                                     ("rebase-merge", "update-refs"))):
            return f"'{branch}' is being rebased ({at}). Finish that with 'git rebase --continue' or '--abort' first"
        if (at / "BISECT_LOG").exists() and branch in lines(at / "BISECT_START"):
            return f"'{branch}' is being bisected ({at}). Finish that with 'git bisect reset' first"
    return None


def inspect(checkout: str, ref: str, commit: str, paths: Iterable[str] = (), whole: bool = True) -> None:
    """Refuse unless the checkout is on ``ref`` at ``commit`` with no uncommitted change: anywhere, or in ``paths``."""
    name = ref.removeprefix("refs/heads/")
    if what := in_progress(checkout):
        raise DirtyWorktree(f"a {what} is in progress in {checkout}. Finish or abort it first; nothing was changed")
    head = _git(checkout, "symbolic-ref", "-q", "HEAD", ok=(0, 1)).decode().strip() or "HEAD"
    if head != ref:
        raise Moved(f"{checkout} is not on '{name}' any more; nothing was changed")
    if _git(checkout, "rev-parse", "HEAD").decode().strip() != commit:
        raise Moved(f"'{name}' moved; nothing was changed")
    raw = _git(checkout, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=no")
    wanted = set(paths)
    dirty = [n[3:] for n in _names(raw) if n[3:] in wanted or (whole and not _JUNK.search(n[3:]))]
    if dirty:
        raise DirtyWorktree(f"'{name}' is checked out in {checkout} with uncommitted changes ({_some(dirty)}). Commit or "
                            "stash them, or pass another target branch; nothing was changed")


def _changes(git: Git, old: str, tree: str) -> dict[str, list[str | None]]:
    raw = git.run_bytes("diff-tree", "-r", "-z", "--no-renames", "--raw", "--no-abbrev", f"{old}^{{tree}}", tree)
    out: dict[str, list[str | None]] = {}
    tokens = _names(raw)
    for meta, path in zip(tokens[::2], tokens[1::2]):
        m1, m2, s1, s2, _ = meta[1:].split()
        out[path] = [None if m1 == "000000" else f"{m1} {s1}", None if m2 == "000000" else f"{m2} {s2}"]
    return out


def _parent(root: Path, path: str, make: bool = False) -> None:
    """Every directory above ``path`` must be a real one: we never write through somebody's link."""
    at = root
    for part in Path(path).parts[:-1]:
        at = at / part
        try:
            mode = os.lstat(at).st_mode
        except FileNotFoundError:
            if not make:
                return
            os.mkdir(at)
            continue
        if not stat.S_ISDIR(mode):
            raise Edited(f"{at} is in the way and would be overwritten. Move it away first; nothing was changed")


def _staged_nothing(root: Path, commit: str) -> bool:
    return not _git(root, "diff-index", "--cached", "--name-only", "-z", commit)


def _value(git: Git, j: Journal) -> str | None:
    """Where the ref is now; None if it, or the worktree it belongs to, is gone."""
    where = j.checkout if j.ref == "HEAD" else git.root
    if not where or not os.path.isdir(where):
        return None
    return git.run("rev-parse", "--verify", "-q", f"{j.ref}^{{commit}}", check=False, cwd=where).strip() or None


def contains(git: Git, commit: str, ancestor: str) -> bool:
    """Is ``ancestor`` part of the history of ``commit``?"""
    if commit == ancestor:
        return True
    known = git.run("rev-parse", "--verify", "-q", f"{ancestor}^{{commit}}", check=False).strip()
    return bool(known) and not git.run("rev-list", "-n1", known, f"^{commit}").strip()


def _reached(git: Git, j: Journal) -> bool:
    now = _value(git, j)
    return now is not None and contains(git, now, j.new)


# ---------------------------------------------------------------------------- the protocol


def carry(git: Git, area: Path, *, kind: str, tx_id: str, ref: str, old: str, new: str, tree: str, checkout: str | None,
          message: str = "", whole: bool = True, unmerged: str = "", swap: bool = True, data: dict | None = None,
          keep: tuple[int, ...] = ()) -> tuple[Journal, list[str]]:
    """Steps 1 to 6: the journal, to be forgotten after the result is recorded, and what the owner has to know.

    On an exception everything is as it was, unless the journal is still there: then ``recover`` completes it.
    ``keep``: file descriptors that Git holds too, so that the caller's lock outlives us while a swap is running.
    """
    top = area / (tx_id if swap else f"{tx_id}-follow")
    if (top / "plan.json").exists():
        raise Refused(f"an earlier operation on {tx_id} has not been cleared up")
    shutil.rmtree(top, ignore_errors=True)
    j = Journal(str(top), kind, tx_id, ref, old, new, tree, checkout, swap=swap, whole=whole, message=message,
                unmerged=unmerged, data=data or {})
    try:
        top.mkdir(parents=True)
        if checkout:
            _prepare(git, j)
        _write_plan(j)
        _at("prepared")
        if checkout:
            _enter(j)
        _at("before swap")
        if swap:
            _swap(git, j, keep)
    except BaseException as e:
        if not (top / "plan.json").exists():
            shutil.rmtree(top, ignore_errors=True)
            raise
        if swap and _reached(git, j):
            raise  # past the commit point: recover() finishes it
        try:
            told = _undo(git, j)
            forget(j)
        except Exception as again:  # noqa: BLE001 - the journal stays, so nothing is lost
            raise GitError(f"{e}; going back did not finish either ({again}). The next call tries again") from e
        if told and isinstance(e, Refused):
            raise type(e)(f"{e}. {' '.join(told)}") from e
        raise
    _at("swapped")
    return j, _install(j) if checkout else follow(git, j, keep)


def _prepare(git: Git, j: Journal) -> None:
    root, top = Path(j.checkout or ""), j.top
    at = gitdir(root)
    j.gitdir = str(at)
    elsewhere = "Switch it to another branch, then try again; nothing was changed"
    if len({os.lstat(d).st_dev for d in (top, root, at)}) > 1:
        raise Refused(f"{root} is on another disk than {top}, so it cannot be updated safely. {elsewhere}")
    j.paths = _changes(git, j.old, j.tree)
    inspect(str(root), j.ref, j.start, j.paths if j.swap else (), j.whole and j.swap)
    if git.run("config", "--type=bool", "--get", "core.sparseCheckout", check=False, cwd=root).strip() == "true":
        raise Refused(f"{root} is a sparse checkout, which cannot be updated safely. {elsewhere}")
    if links := [p for p, e in j.paths.items() if any(x and x.startswith("160000") for x in e)]:
        raise Refused(f"a submodule changes ({_some(links)}), which cannot be updated safely in {root}. {elsewhere}")
    flags = {n[2:]: n[0] for n in _names(_git(root, "ls-files", "-v", "-z"))}
    if hidden := [p for p in j.paths if flags.get(p, "H") == "S" or flags.get(p, "H").islower()]:
        raise Refused(f"{_some(hidden)}: marked assume-unchanged or skip-worktree in {root}, so Git cannot tell whether "
                      "you changed it, and it would be overwritten. Clear the mark with 'git update-index "
                      "--no-assume-unchanged' or '--no-skip-worktree', then try again; nothing was changed")
    # What is there now. That it is unchanged is checked later, under the lock.
    replaced = set()
    for p, (before, _) in j.paths.items():
        found = _print(root / p)
        if before and found:
            j.seen[p] = found
            replaced.add(tuple(found[:2]))
    blocked = []
    for p, (before, after) in j.paths.items():
        if not after:
            continue
        found = _print(root / p)
        # On a case-insensitive disk the "new" name may be the old file, which goes away first.
        if not before and found and tuple(found[:2]) not in replaced and not stat.S_ISDIR(found[2]):
            blocked.append(p)
        for up in Path(p).parents:
            if str(up) not in (".", *j.dirs) and not os.path.lexists(root / up):
                j.dirs.append(str(up))
    if blocked:
        raise Edited(f"{_some(blocked)}: not tracked in {root} and would be overwritten. Move it away or commit it, then "
                     "try again; nothing was changed")
    j.dirs.sort(key=len)

    stage = top / "stage"
    stage.mkdir()
    (top / "aside").mkdir()
    _build_index(j)
    new = [p for p, (_, after) in j.paths.items() if after]
    if new:
        # Written by Git, for line endings and filters. The stage is empty, so .gitattributes is read from the new
        # index, as in a real checkout.
        _git(stage, f"--git-dir={at}", f"--work-tree={stage}", "checkout-index", "-z", "--stdin",
             index=top / "index.plain", input=b"\0".join(map(os.fsencode, new)) + b"\0")
    for p in new:
        found = _print(stage / p)
        if found is None:
            raise GitError(f"could not write {p}")
        j.made[p] = found
    (top / "index.new").touch()
    (top / "HEAD.new").touch()
    try:
        os.link(top / "index.new", top / "probe")
    except OSError:
        raise Refused(f"the disk of {root} has no hard links, so it cannot be updated safely. {elsewhere}") from None


def _build_index(j: Journal) -> None:
    """Paths that do not change keep their recorded times, so Git need not read those files again."""
    root, work = Path(j.checkout or ""), j.top / "index.work"
    shutil.copyfile(Path(j.gitdir) / "index", work)
    if not _staged_nothing(root, j.old):
        raise DirtyWorktree(f"{root} has staged changes. Commit or unstage them, or pass another target branch; "
                            "nothing was changed")
    _git(root, "read-tree", "-i", "-m", f"{j.old}^{{tree}}", j.tree, index=work)
    shutil.copyfile(work, j.top / "index.plain")
    if j.unmerged:
        _git(root, "update-index", "-z", "--index-info", index=work, input=os.fsencode(j.unmerged))


def _finish_index(j: Journal) -> None:
    _git(j.checkout, "update-index", "-q", "--refresh", index=j.top / "index.work", ok=(0, 1))
    with open(j.top / "index.new", "r+b") as f:  # in place: this very file is the lock
        f.write((j.top / "index.work").read_bytes())
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def _write_plan(j: Journal) -> None:
    # A Git directory of our own that shares the refs. Used from here, update-ref does not want HEAD.lock, which we hold.
    own = j.top / "git"
    own.mkdir()
    (own / "HEAD").write_text(j.old + "\n")
    with open(j.top / "plan.tmp", "w") as f:
        f.write(json.dumps(asdict(j)))  # ASCII, so names that are not valid UTF-8 survive
        f.flush()
        os.fsync(f.fileno())
    os.rename(j.top / "plan.tmp", j.top / "plan.json")


def _take(lock: Path, ours: Path) -> None:
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            os.link(ours, lock)
            return
        except FileExistsError:
            if time.monotonic() > deadline:
                raise Refused(f"{lock} exists: another Git command is running there, or one was killed. Wait for it, or "
                              "delete the file if none is running; nothing was changed") from None
            time.sleep(0.05)


def _ours(lock: Path, src: Path) -> bool:
    a, b = _print(lock), _print(src)
    return a is not None and b is not None and a[:2] == b[:2]


def _drop(j: Journal) -> None:
    for lock, src in (("index.lock", "index.new"), ("HEAD.lock", "HEAD.new")) if j.gitdir else ():
        if _ours(Path(j.gitdir) / lock, j.top / src):
            os.unlink(Path(j.gitdir) / lock)


def _enter(j: Journal) -> None:
    root, at, top = Path(j.checkout or ""), Path(j.gitdir), j.top
    _take(at / "index.lock", top / "index.new")
    _at("index locked")
    if j.ref != "HEAD":
        _take(at / "HEAD.lock", top / "HEAD.new")
    _at("head locked")
    inspect(str(root), j.ref, j.start, j.paths if j.swap else (), j.whole and j.swap)
    if not _staged_nothing(root, j.old):
        raise DirtyWorktree(f"{root} has staged changes; nothing was changed")
    if not j.swap and _git(root, "diff-files", "--name-only", "-z"):
        raise DirtyWorktree(f"{root} has uncommitted changes")
    _at("checked")
    for p, (before, _) in j.paths.items():
        if not before:
            continue
        _parent(root, p)
        dst = top / "aside" / p
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(root / p, dst)
        except FileNotFoundError:
            raise Edited(f"{p} was removed meanwhile; nothing was changed") from None
        _at("set aside")
        if _print(dst) != j.seen.get(p):
            raise Edited(f"{p} was edited meanwhile; nothing was changed")
    for p, (_, after) in j.paths.items():
        if after:
            _place(root, p, top / "stage" / p)
            _at("placed")
    _finish_index(j)
    _at("index written")


def _vacant(path: Path) -> bool:
    """Is nothing there? Empty directories do not count and go away: Git does not know them."""
    if path.is_dir() and not path.is_symlink():
        for d, _, _ in os.walk(path, topdown=False):
            try:
                os.rmdir(d)
            except OSError:
                break
    return not os.path.lexists(path)


def _place(root: Path, p: str, src: Path) -> None:
    """Put ``src`` at ``p`` unless something is there. Never overwrites."""
    _parent(root, p, make=True)
    dst = root / p
    _vacant(dst)
    try:
        if src.is_symlink():
            os.symlink(os.readlink(src), dst)
        elif src.is_dir():  # somebody replaced a file by a directory, and it goes back
            if os.path.lexists(dst):
                raise FileExistsError
            os.rename(src, dst)
        else:
            os.link(src, dst)
    except FileExistsError:
        raise Edited(f"{p}: something untracked is there and would be overwritten; nothing was changed") from None


def _swap(git: Git, j: Journal, keep: tuple[int, ...]) -> None:
    args = ["update-ref", "-m", " ".join(j.message.split()) or f"helix: {j.tx_id}"]
    try:
        if j.ref == "HEAD":
            _git(j.checkout, *args, "--no-deref", "HEAD", j.new, j.old, keep=keep)
        else:
            (j.top / "git" / "commondir").write_text(f"{commondir(git)}\n")
            _git(git.root, f"--git-dir={j.top / 'git'}", *args, j.ref, j.new, j.old, keep=keep)
    except GitError as e:
        now = _value(git, j)
        if now == j.new:
            return
        if now != j.old:
            raise Moved(f"'{j.name}' moved while committing; nothing was changed") from e
        raise


def _install(j: Journal) -> list[str]:
    """Step 6. Returns what the owner has to know."""
    at, top, root = Path(j.gitdir), j.top, Path(j.checkout or "")
    if _ours(at / "index.lock", top / "index.new"):
        os.rename(at / "index.lock", at / "index")
    _at("index installed")
    log = at / "logs" / "HEAD"
    if j.swap and j.ref != "HEAD" and log.is_file() and _ours(at / "HEAD.lock", top / "HEAD.new"):
        # We hold the lock under which Git writes this log, and Git itself skipped it, see _write_plan.
        with log.open("a") as f:
            f.write(f"{j.old} {j.new} Helix <helix@localhost> {int(time.time())} +0000\t"
                    f"{' '.join(j.message.split()) or 'helix'}\n")
    _drop(j)
    _at("unlocked")
    told = _spare(j, {p: top / "aside" / p for p in j.seen if _print(top / "aside" / p) not in (None, j.seen[p])},
                  "was saved again while it was being replaced; that version")
    if over := [p for p in j.made if not _same(j, p, root / p)]:  # perhaps an old version from an editor
        told.append(f"{_some(over)} was saved right after the change of {j.tx_id} had been put there, which may have taken that "
                    f"change out again. Look at 'git diff' in {root}.")
    for p, (before, after) in j.paths.items():
        if before and not after:
            for d in Path(p).parents[:-1]:  # directories that the deletion left empty go too, as in Git
                try:
                    os.rmdir(root / d)
                except FileNotFoundError:
                    continue  # done before an interruption
                except OSError:
                    break
    return told


def _spare(j: Journal, files: dict[str, Path], why: str) -> list[str]:
    """Move files that hold somebody's work out of our directory."""
    if not files:
        return []
    base, n = j.top.parent.parent / "kept", 1
    while (base / f"{j.tx_id}-{n}").exists():
        n += 1
    for p, src in files.items():
        dst = base / f"{j.tx_id}-{n}" / p
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.rename(src, dst)
    return [f"{_some(files)} {why} is kept in {base / f'{j.tx_id}-{n}'}."]


def _undo(git: Git, j: Journal, crashed: bool = False) -> list[str]:
    """Back to how it was, from any point before the swap. Can be repeated. Returns what the owner has to know."""
    if not j.checkout:
        return []
    root, top, told = Path(j.checkout), j.top, []
    aside = {p: top / "aside" / p for p in j.seen if os.path.lexists(top / "aside" / p)}
    changed = {p for p, src in aside.items() if _print(src) != j.seen[p]}  # the others are versions that Git has
    if not root.is_dir():
        return _spare(j, {p: aside[p] for p in changed}, "belongs to a checkout that is gone and")
    adopted: set[str] = set()
    now = _value(git, j)
    if crashed and now and now != j.start:
        # Somebody removed our locks and committed files that we had put there: now they are theirs.
        theirs = _changes(git, now, j.tree)
        adopted = {p for p in j.paths if p not in theirs}
        if adopted:
            told.append(f"{now[:12]} on '{j.name}' already contains {_some(adopted)} from {j.tx_id}, without the rest and "
                        "without a test of that combination. Look at that commit.")
    keep: dict[str, Path] = {}
    left, mixed = [], []
    for p in reversed(j.paths):
        if p in adopted or not j.paths[p][1]:
            continue
        found, made = _print(root / p), j.made.get(p)
        if _same(j, p, root / p):
            out = top / "undone" / p
            out.parent.mkdir(parents=True, exist_ok=True)
            os.rename(root / p, out)
            if _same(j, p, out):
                os.unlink(out)
                continue
            try:  # saved between the look and the rename
                _place(root, p, out)
            except Edited:
                keep[p] = out
        elif not found or not made or found[:2] != made[:2]:
            continue  # not placed yet, or replaced by a file of theirs
        (mixed if p in aside else left).append(p)
    for p, src in aside.items():
        if p in adopted and p not in changed:
            continue
        free = _vacant(root / p)
        if free or _same_file(root / p, src):
            try:
                if free:
                    _place(root, p, src)
                if os.path.lexists(src):
                    os.unlink(src)
                continue
            except Edited:
                pass
        if p in changed:
            keep[p] = src
        elif p not in mixed:
            mixed.append(p)
    told += _spare(j, keep, "was changed in two places; the version that is not in the checkout")
    if left or mixed:
        told.append(f"{_some([*left, *mixed])} was edited after the change of {j.tx_id} had been put there, so it is left as it "
                    f"is in {root}. Compare it with 'git diff' before you commit it.")
    for d in reversed(j.dirs):
        try:
            os.rmdir(root / d)
        except OSError:
            pass
    _drop(j)
    return told


def _same_file(a: Path, b: Path) -> bool:
    x, y = _print(a), _print(b)
    return x is not None and x == y


def _same(j: Journal, p: str, at: Path) -> bool:
    """Is the file at ``at`` the one we made for ``p``, untouched?"""
    found, made = _print(at), j.made.get(p)
    if not found or not made:
        return False
    if stat.S_ISLNK(made[2]):
        return stat.S_ISLNK(found[2]) and os.readlink(at) == os.readlink(j.top / "stage" / p)
    return found == made


# ---------------------------------------------------------------------------- after a crash


def pending(area: Path) -> list[Journal]:
    """Operations that did not finish. Call it only while holding the lock that guards ``area``."""
    out = []
    for top in sorted(area.glob("*")) if area.is_dir() else ():
        if (top / "plan.json").is_file():
            out.append(Journal(**json.loads((top / "plan.json").read_text())))
        else:
            shutil.rmtree(top, ignore_errors=True)  # I4
    return sorted(out, key=lambda j: j.swap)  # a checkout that was following goes back first, then its journal retries


def recover(git: Git, j: Journal, keep: tuple[int, ...] = ()) -> tuple[bool, list[str]]:
    """Finish it if the ref got there, undo it if not: (finished, what the owner has to know). The caller
    records a finished one and calls ``forget``; an undone one is forgotten here."""
    if not j.swap or not _reached(git, j):
        told = _undo(git, j, crashed=True)
        forget(j)
        return False, told
    if j.checkout is None:
        return True, follow(git, j, keep)
    if not Path(j.checkout).is_dir():
        return True, []
    told = [] if _ours(Path(j.gitdir) / "index.lock", j.top / "index.new") else _reindex(git, j)
    return True, told + _install(j)


def _reindex(git: Git, j: Journal) -> list[str]:
    """The ref is there and our index.lock is gone: it was installed, or somebody deleted it."""
    root = Path(j.checkout or "")
    if _value(git, j) == j.new and _staged_nothing(root, j.old) and j.paths:
        _build_index(j)
        _finish_index(j)
        _take(Path(j.gitdir) / "index.lock", j.top / "index.new")
        return []
    if j.kind == "rebase" or _staged_nothing(root, j.new) or _staged_nothing(root, "HEAD"):
        return []
    return [f"What is staged in {root} may undo {j.tx_id}. If that is not your doing, run 'git reset' there; it keeps "
            "the files."]


def follow(git: Git, j: Journal, keep: tuple[int, ...] = ()) -> list[str]:
    """Somebody switched to the branch while it was being moved, so their files are still the old ones."""
    told = []
    for c in checkouts_of(git, j.name):
        if _value(git, j) != j.new or _staged_nothing(Path(c), j.new) or not _staged_nothing(Path(c), j.old):
            continue
        try:
            sub, more = carry(git, j.top.parent, kind="follow", tx_id=j.tx_id, ref=j.ref, old=j.old, new=j.new,
                              tree=j.tree, checkout=c, swap=False, keep=keep)
            forget(sub)
            told += more
        except (ValueError, GitError, OSError) as e:
            told.append(f"{c} is on '{j.name}' but still has the files from before {j.tx_id} ({e}). What 'git status' shows "
                        "as staged there would undo it.")
    return told


def checkouts_of(git: Git, branch: str) -> list[str]:
    """Worktrees that have ``branch`` checked out, the user's main one included."""
    out, path = [], ""
    for line in _names(git.run_bytes("worktree", "list", "--porcelain", "-z")):
        if line.startswith("worktree "):
            path = line[9:]
        elif line == f"branch refs/heads/{branch}" and os.path.isdir(path):
            out.append(path)
    return out


def forget(j: Journal) -> None:
    """Everything is recorded. The plan goes first, so an interruption leaves only rubbish (I4)."""
    (j.top / "plan.json").unlink(missing_ok=True)
    _at("forgotten")
    shutil.rmtree(j.top, ignore_errors=True)
