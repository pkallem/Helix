"""Build and check out the trees that verification compares, without touching the user's repository.

All work happens in a private bare repository that borrows the original's objects. Its configuration is
ours alone, so a ``.gitattributes`` file in the repository can name filter, diff or merge drivers but none
of them is defined and nothing runs. The user's refs, index and worktree list stay as they were.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import weakref
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..core.gitio import Git, GitError, check_ref
from .sandbox import make_box

# Never part of a change, even in repositories without a .gitignore.
_JUNK = [".DS_Store", "__pycache__/", "*.pyc", ".pytest_cache/", ".hypothesis/", "node_modules", ".venv/",
         "/.helix-state/"]  # fmt: skip


class Trees:
    def __init__(self, root: str | Path, publish: bool = False):
        """With ``publish``, new objects go to the repository's own object store, so it can refer to them."""
        origin = Git(root)
        self._objects: Path | None = None
        self.top = Path(tempfile.mkdtemp(prefix="helix-verify-")).resolve()
        self._cleanup = weakref.finalize(self, shutil.rmtree, self.top, True)
        self.gitdir = self.top / "repo.git"
        self._lock, self._snap_lock = threading.Lock(), threading.Lock()
        self._free: list[tuple[str, Path]] = []  # (tree currently checked out, box)
        self._made = 0
        self._known: dict[tuple[str, str], str] = {}  # facts about commits never change
        self._listings: dict[str, dict[str, str]] = {}

        fmt = origin.run("rev-parse", "--show-object-format").strip() or "sha1"
        self.git("init", "-q", "--bare", "--template=", f"--object-format={fmt}", str(self.gitdir), bare=True)
        common = (origin.root / origin.run("rev-parse", "--git-common-dir").strip()).resolve()
        objects = common / "objects"
        self._objects = objects if publish else None
        borrowed = [str(objects)]
        nested = objects / "info" / "alternates"  # relative entries are not followed transitively
        if nested.is_file():
            borrowed += [str((objects / x).resolve()) for x in nested.read_text().splitlines() if x[:1] not in ("", "#")]
        info = self.gitdir / "objects" / "info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "alternates").write_text("\n".join(borrowed) + "\n")
        if (common / "shallow").is_file():
            shutil.copyfile(common / "shallow", self.gitdir / "shallow")

        # Honour the user's own ignore files: they decide what counts as an untracked change.
        user = origin.run("config", "--path", "--get", "core.excludesFile", check=False).strip()
        ignores = [common / "info" / "exclude", Path(user or "~/.config/git/ignore").expanduser()]
        text = "\n".join([*(p.read_text(errors="replace") for p in ignores if p.is_file()), *_JUNK])
        (self.gitdir / "info").mkdir(exist_ok=True)
        (self.gitdir / "info" / "exclude").write_text(text + "\n")

    def close(self) -> None:
        self._cleanup()

    def git(self, *args: str, index: Path | None = None, work: Path | None = None, bare: bool = False,
            input: bytes | None = None, ok: tuple[int, ...] = (0,)) -> bytes:  # fmt: skip
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C", "HOME": str(self.top),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
            **{f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER")
               for k, v in (("NAME", "helix"), ("EMAIL", "verify@localhost"), ("DATE", "@1 +0000"))},
        }  # fmt: skip
        if self._objects:
            env["GIT_OBJECT_DIRECTORY"] = str(self._objects)
        if index:
            env["GIT_INDEX_FILE"] = str(index)
        where = [] if bare else [f"--git-dir={self.gitdir}"]
        if not bare:
            where.append(f"--work-tree={work or self.top}")
        cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *where, *args]
        p = subprocess.run(cmd, cwd=work or self.top, env=env, input=input, capture_output=True)
        if p.returncode not in ok:
            raise GitError(f"git {args[0]}: {p.stderr.decode(errors='replace').strip()[-500:]}")
        return p.stdout

    def _line(self, *args: str, **kw) -> str:
        return self.git(*args, **kw).decode(errors="replace").strip()

    # -------------------------------------------------------------------------- commits

    def resolve(self, ref: str) -> str:
        return self._line("rev-parse", "--verify", "--end-of-options", check_ref(ref) + "^{commit}")

    def tree(self, commit: str) -> str:
        key = ("tree", commit)
        if key not in self._known:
            self._known[key] = self._line("rev-parse", "--verify", "--end-of-options", check_ref(commit) + "^{tree}")
        return self._known[key]

    def merge_base(self, a: str, b: str) -> str | None:
        return self._line("merge-base", check_ref(a), check_ref(b), ok=(0, 1)) or None

    def commit(self, tree: str, *parents: str) -> str:
        made = self._line("commit-tree", tree, *(x for p in parents for x in ("-p", p)), "-m", "verify")
        self._known["tree", made] = tree
        return made

    def snapshot(self, worktree: str | Path) -> str:
        """Commit the exact state of a worktree: staged, unstaged and untracked, minus ignored files."""
        work = Path(worktree).resolve()
        try:
            head = self.resolve(Git(work).head())
        except GitError:
            head = None  # a plain directory, or an unborn branch
        index = self.top / f"index-{hashlib.sha1(os.fsencode(work)).hexdigest()[:16]}"
        with self._snap_lock:
            if head:  # keeps cached stat data from last time, so unchanged files are not hashed again
                self.git("read-tree", "--reset", head, index=index)
            else:
                self.git("read-tree", "--empty", index=index)
            listed = self.git("ls-files", "-z", "-co", "--exclude-standard", index=index, work=work)
            linked: dict[str, bool] = {"": False}

            def under_link(d: str) -> bool:
                if d not in linked:
                    linked[d] = under_link(os.path.dirname(d)) or (work / d).is_symlink()
                return linked[d]

            keep, gone = [], []
            for name in dict.fromkeys(os.fsdecode(n) for n in listed.split(b"\0") if n):
                full = work / name
                if under_link(os.path.dirname(name)):
                    gone.append(name)
                elif name.endswith("/") or (full.is_dir() and not full.is_symlink()):
                    continue  # nested repository or submodule: keep whatever HEAD records
                else:
                    keep.append(name)
            for flag, names in (("--force-remove", gone), ("--remove", keep)):
                if names:
                    data = b"\0".join(map(os.fsencode, names)) + b"\0"
                    self.git("update-index", "--add", "--replace", flag, "-z", "--stdin", index=index, work=work, input=data)
            tree = self._line("write-tree", index=index)
        if head and self.tree(head) == tree:
            return head
        return self.commit(tree, *([head] if head else []))

    def merge(self, ours: str, theirs: str) -> tuple[str, list[str]]:
        """Three-way merge of two commits from their real merge base: (tree, sorted conflicted files).

        The result depends on the two commits and the Git version only. User configuration has no say, and
        attributes come from ``ours``: built-in drivers such as ``merge=union`` work, custom ones do not run.
        """
        attributes = {p: s for p, s in self.files(ours).items() if p.rsplit("/", 1)[-1] == ".gitattributes"}
        with tempfile.TemporaryDirectory(prefix="attrs-", dir=self.top) as d:
            blobs = self.blobs(list(attributes.values()))
            for path, sha in attributes.items():
                target = Path(d) / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blobs[sha])
            out = self.git("merge-tree", "--write-tree", "-z", "--name-only", "--no-messages", ours, theirs,
                           work=Path(d), ok=(0, 1))  # fmt: skip
        tree, *files = [os.fsdecode(x) for x in out.split(b"\0") if x]
        return tree, sorted(set(files))

    def without(self, combined: str, side: str, base: str) -> tuple[str, list[str]]:
        """``combined`` with the change base..side taken out again, as git revert would do it."""
        start = self.commit(self.tree(side))
        return self.merge(self.commit(self.tree(combined), start), self.commit(self.tree(base), start))

    def changed(self, a: str, b: str) -> list[str]:
        out = self.git("diff-tree", "-r", "-z", "--name-only", "--no-renames", self.tree(a), self.tree(b))
        return [os.fsdecode(x) for x in out.split(b"\0") if x]

    def files(self, commit: str) -> dict[str, str]:
        """path -> blob id of regular files. Treat the result as read-only."""
        tree = self.tree(commit)
        with self._lock:
            if tree in self._listings:
                return self._listings[tree]
        out = {}
        for rec in self.git("ls-tree", "-r", "-z", tree).split(b"\0"):
            if rec:
                meta, path = rec.split(b"\t", 1)
                mode, _, sha = meta.split()
                if mode in (b"100644", b"100755"):
                    out[os.fsdecode(path)] = sha.decode()
        with self._lock:
            self._listings[tree] = out
            while len(self._listings) > 16:
                self._listings.pop(next(iter(self._listings)))
        return out

    def blobs(self, shas: list[str]) -> dict[str, bytes]:
        shas = list(dict.fromkeys(shas))
        if not shas:
            return {}
        data = self.git("cat-file", "--batch", input=("\n".join(shas) + "\n").encode())
        out, i = {}, 0
        for sha in shas:
            nl = data.index(b"\n", i)
            size = int(data[i:nl].split()[2])
            out[sha] = data[nl + 1 : nl + 1 + size]
            i = nl + size + 2
        return out

    # -------------------------------------------------------------------------- checkouts

    @contextmanager
    def box(self, commit: str) -> Iterator[Path]:
        """A clean checkout in a reusable sandbox box. Whatever a previous run left behind is removed."""
        tree = self.tree(commit)
        with self._lock:
            pick = next((i for i, (t, _) in enumerate(self._free) if t == tree), len(self._free) - 1)
            box = self._free.pop(pick)[1] if self._free else None
            self._made += box is None
            number = self._made
        try:
            path = self._checkout(box, tree) if box else None
        except (GitError, OSError):
            path = None  # sandboxed code can leave files that git cannot clean; start afresh
        if path is None:
            if box:
                shutil.rmtree(box, ignore_errors=True)
                with self._lock:
                    self._made += 1
                    number = self._made
            path = self._checkout(make_box(self.top / f"box-{number}"), tree)
        try:
            yield path
        finally:
            with self._lock:
                self._free.append((tree, path))

    def _checkout(self, box: Path, tree: str) -> Path:
        for d in ("tree", "tmp"):
            if (box / d).is_symlink() or not (box / d).is_dir():
                raise OSError("box was tampered with")
        shutil.rmtree(box / "tmp")
        (box / "tmp").mkdir()
        work, index = box / "tree", self.top / f"{box.name}.index"
        self.git("read-tree", "--reset", "-u", tree, index=index, work=work)
        self.git("clean", "-ffdxq", index=index, work=work)
        return box


def merge_commits(root: str | Path, ours: str, theirs: str) -> tuple[str, list[str]]:
    """The merge the verifier tests, with the resulting tree stored in the repository at ``root``.

    Whoever publishes a verified change must use this: ``git merge-tree`` run directly in the repository
    follows the user's merge settings and drivers and can produce a tree that was never tested.
    """
    trees = Trees(root, publish=True)
    try:
        return trees.merge(trees.resolve(ours), trees.resolve(theirs))
    finally:
        trees.close()
