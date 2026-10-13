"""Run untrusted commands with the strongest isolation this machine really provides.

``Sandbox.select`` tries macOS ``sandbox-exec``, then Linux ``bwrap``. If neither works it refuses, unless the
caller explicitly accepts a bare process, which protects nothing. A mode is accepted as isolating only after a probe has run inside it and failed to read, write and connect where
it should not. What we report is therefore what was measured, not what the mode is supposed to do.

A *box* is a directory holding ``tree/`` (the working directory) and ``tmp/`` (HOME and TMPDIR). Those
two are the only writable places, and the box itself is not readable from inside.

Known limits: macOS has no per-tree memory or process limit, so those two are enforced by polling and a
short spike can exceed them. There is no total disk quota, only a per-file size limit.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

MAC = sys.platform == "darwin"
POLL = 0.1


ALLOW_UNSANDBOXED = "HELIX_ALLOW_UNSANDBOXED"


class IsolationUnavailable(RuntimeError):
    """No isolating mode on this machine passed the probe, and nobody agreed to run without one."""


def _how_to_isolate() -> str:
    if MAC:
        return ("sandbox-exec, which is part of macOS, did not work here. It cannot start inside another sandbox, "
                "so try from an ordinary terminal.")  # fmt: skip
    if not sys.platform.startswith("linux"):
        return "Helix has a sandbox for macOS and for Linux only."
    if shutil.which("bwrap"):
        return ("bwrap is installed but did not work here. It needs unprivileged user namespaces, which some "
                "distributions and most containers restrict.")  # fmt: skip
    return ("Install bubblewrap: `sudo apt install bubblewrap` (Debian, Ubuntu), `sudo dnf install bubblewrap` (Fedora) "
            "or `sudo pacman -S bubblewrap` (Arch).")  # fmt: skip


@dataclass(frozen=True)
class Limits:
    timeout: float = 120.0
    cpu_seconds: int = 120  # per process
    memory_mb: int = 2048  # whole process tree when polled, per process with RLIMIT_AS
    processes: int = 64
    output_bytes: int = 4_000_000
    file_mb: int = 256  # largest single file


@dataclass
class SandboxResult:
    returncode: int
    output: str  # the tail of stdout and stderr, interleaved
    seconds: float
    timed_out: bool = False
    killed: str = ""  # why we stopped it, if we did


# Resource limits are applied by a tiny trusted launcher: preexec_fn is not safe in a threaded parent.
_LAUNCH = """
import json, os, resource, sys
for name, value in json.loads(sys.argv[1]).items():
    try:
        resource.setrlimit(getattr(resource, name), (value, value))
    except (ValueError, OSError, AttributeError):
        pass
os.execv(sys.argv[2], sys.argv[2:])
"""

_PROBE = """
import json, os, resource, socket, sys
outside, port, home = sys.argv[1], int(sys.argv[2]), sys.argv[3]
def attempt(f):
    try:
        f()
        return True
    except OSError:
        return False
def connect():
    s = socket.socket(); s.settimeout(2); s.connect(("127.0.0.1", port))
print(json.dumps({
    "read": attempt(lambda: open(outside + "/secret").read()) or attempt(lambda: os.listdir(home)),
    "write": attempt(lambda: open(outside + "/written", "w").close()),
    "network": attempt(connect),
    "env": sorted(os.environ),
    "own": attempt(lambda: open(os.environ["TMPDIR"] + "/x", "w").close()),
    "limits": {n: resource.getrlimit(getattr(resource, n))[0]
               for n in ("RLIMIT_CPU", "RLIMIT_FSIZE", "RLIMIT_AS") if hasattr(resource, n)},
}))
"""


# What a child sees when we pass our own small environment; the last three are added by libc and Python.
_ENV_NAMES = {"PATH", "HOME", "TMPDIR", "LANG", "PYTHONDONTWRITEBYTECODE", "PYTHONHASHSEED",
              "LC_CTYPE", "PWD", "__CF_USER_TEXT_ENCODING"}  # fmt: skip


# ------------------------------------------------------------------ what a tool may read


def _hops(path: Path) -> list[Path]:
    """Every symlink visited while resolving ``path``, then the final target."""
    p, seen = Path(os.path.abspath(path)), []
    for _ in range(40):
        link = next((q for q in [*reversed(p.parents), p] if q.is_symlink()), None)
        if link is None:
            break
        seen.append(link)
        p = Path(os.path.normpath(link.parent / os.readlink(link) / p.relative_to(link)))
    return [*seen, p]


def tool_grants(executable: str | Path) -> list[Path]:
    """Paths an executable needs in order to start: its links, its installation and its virtualenv.

    Only the bin, lib, libexec and include directories of an installation prefix are granted, so a tool
    in ~/.local/bin does not open up ~/.local/share. Nothing is executed to find this out.
    """
    exe = Path(os.path.abspath(executable))
    out = _hops(exe)
    prefix = out[-1].parent.parent
    out += [prefix / d for d in ("bin", "lib", "libexec", "include") if (prefix / d).is_dir()]
    venv = exe.parent.parent
    if (venv / "pyvenv.cfg").is_file():
        out.append(venv)
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------- process census

_libc = ctypes.CDLL(None, use_errno=True)
if MAC:
    _libc.sandbox_check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]


def _pids() -> list[int]:
    if MAC:
        buf = (ctypes.c_int * 16384)()
        return [p for p in buf[: _libc.proc_listallpids(buf, ctypes.sizeof(buf))] if p > 1]
    return [int(d) for d in os.listdir("/proc") if d.isdigit()] if os.path.isdir("/proc") else []


def _rss(pid: int) -> int:
    if MAC:
        info = (ctypes.c_uint64 * 12)()  # struct proc_taskinfo; the second field is the resident size
        return info[1] if _libc.proc_pidinfo(pid, 4, ctypes.c_uint64(0), info, 96) == 96 else 0
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


def _in_box(pid: int, box: Path) -> bool:
    """Ask the kernel whether ``pid`` runs under this box's profile.

    Only that profile allows reading box/tmp while denying box. A process cannot leave its sandbox, so
    this finds children that called setsid or were reparented, which a process-group kill misses.
    """

    def denied(path: Path) -> int:
        no_report = 0x40000000
        return _libc.sandbox_check(pid, b"file-read-data", 1 | no_report, ctypes.c_char_p(os.fsencode(path)))

    return denied(box) == 1 and denied(box / "tmp") == 0


def _in_group(pid: int, pgid: int) -> bool:
    try:
        return os.getpgid(pid) == pgid
    except OSError:
        return False


# ----------------------------------------------------------------------------- sandbox


def _quote(path: Path) -> str:
    text = str(path)
    if "\n" in text or "\0" in text:
        raise ValueError(f"unusable path: {text!r}")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _seatbelt(box: Path, reads: list[Path]) -> str:
    system = ["/usr", "/bin", "/sbin", "/System", "/Library", "/opt", "/private/etc", "/dev",
              "/private/var/select", "/private/var/db/timezone"]  # fmt: skip
    subs = " ".join(f"(subpath {_quote(p)})" for p in [*map(Path, system), *reads, box / "tree", box / "tmp"])
    parents = " ".join(f"(path-ancestors {_quote(p)})" for p in [*reads, box / "tree"])
    tree, tmp = _quote(box / "tree"), _quote(box / "tmp")
    # Mach lookups stay denied: Launch Services and launchd would start programs outside the sandbox.
    return f"""(version 1)
(deny default)
(allow process-exec* process-fork sysctl-read)
(allow signal process-info* (target same-sandbox))
(allow file-read* (literal "/") (literal "/etc") (literal "/var") (literal "/tmp") {subs})
(allow file-read-metadata {parents})
(deny file-read-data (literal {_quote(box)}))
(deny file-read* (subpath "/opt/homebrew/var") (subpath "/usr/local/var") (subpath "/Library/Keychains"))
(allow file-write* (subpath {tree}) (subpath {tmp}) (literal "/dev/null"))
(deny file-write-unlink (literal {tree}) (literal {tmp}))
(allow file-ioctl (literal "/dev/null"))
(allow ipc-posix-sem (ipc-posix-name-regex #"^/mp-"))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))
"""


def _bwrap(box: Path, reads: list[Path]) -> list[str]:
    args = ["--unshare-all", "--die-with-parent", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    system = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/passwd", "/etc/localtime"]
    for p in [*system, *map(str, reads)]:
        args += ["--ro-bind-try", p, p]
    for d in (box / "tree", box / "tmp"):
        args += ["--bind", str(d), str(d)]
    return [*args, "--chdir", str(box / "tree"), "--"]


@dataclass
class Sandbox:
    mode: str  # sandbox-exec | bwrap | bare-process
    limits: Limits = field(default_factory=Limits)
    enforced: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def isolated(self) -> bool:
        return self.mode != "bare-process" and not {"file reads", "file writes", "network"} & set(self.missing)

    def describe(self) -> str:
        text = f"{self.mode}: enforced {', '.join(self.enforced) or 'nothing'}"
        if self.missing:
            text += f"; NOT enforced {', '.join(self.missing)}"
        return text if self.isolated else "NOT ISOLATED, " + text

    @classmethod
    def select(cls, limits: Limits | None = None, require_isolation: bool = True) -> Sandbox:
        """``require_isolation=False`` accepts a bare process if nothing better works. Only the person whose
        machine this is can decide that; a repository cannot."""
        limits = limits or Limits()
        modes = [m for m, tool in (("sandbox-exec", "/usr/bin/sandbox-exec"), ("bwrap", "bwrap"))
                 if shutil.which(tool) and (m != "sandbox-exec" or MAC)]  # fmt: skip
        for mode in modes:
            sandbox = cls(mode, limits)
            if sandbox._probe() and sandbox.isolated:
                return sandbox
        if require_isolation:
            raise IsolationUnavailable(f"no working sandbox, so nothing from the repository was run. {_how_to_isolate()}")
        bare = cls("bare-process", limits)
        if not bare._probe():
            raise IsolationUnavailable("cannot start a subprocess, so nothing from the repository was run")
        return bare

    def _probe(self) -> bool:
        """Try to break out from inside, and record what was really blocked."""
        with tempfile.TemporaryDirectory(prefix="rg-probe-") as d, socket.create_server(("127.0.0.1", 0)) as srv:
            top = Path(d).resolve()
            box, outside = make_box(top / "box"), top / "outside"
            outside.mkdir()
            (outside / "secret").write_text("x")
            home = os.path.expanduser("~")
            argv = [sys.executable, "-I", "-S", "-c", _PROBE, str(outside), str(srv.getsockname()[1]), home]
            res = self.run(argv, box, reads=tool_grants(sys.executable), timeout=15)
        try:
            seen = json.loads(res.output)
        except ValueError:
            return False
        if not seen["own"]:
            return False
        got = seen["limits"]
        checks = {
            "file reads": not seen["read"],
            "file writes": not seen["write"],
            "network": not seen["network"],
            "clean environment": set(seen["env"]) <= _ENV_NAMES,
            "cpu time": got.get("RLIMIT_CPU") == self.limits.cpu_seconds,
            "file size": got.get("RLIMIT_FSIZE") == self.limits.file_mb << 20,
            "output size": True,
            "timeout": True,
            "memory (polled)" if MAC else "memory per process": MAC
            or got.get("RLIMIT_AS") == self.limits.memory_mb << 20,
            "process count (polled)": bool(_pids()),
            "cleanup of detached processes": self.mode != "bare-process",
        }
        self.enforced = [k for k, ok in checks.items() if ok]
        self.missing = [k for k, ok in checks.items() if not ok]
        return True

    def _members(self, pgid: int, box: Path, skip: frozenset[int] = frozenset()) -> list[int]:
        pids = [p for p in _pids() if p not in skip]
        if self.mode == "sandbox-exec":
            return [p for p in pids if _in_box(p, box)]
        return [p for p in pids if _in_group(p, pgid)]

    def _kill(self, pgid: int, box: Path) -> None:
        deadline = time.monotonic() + 5
        while True:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            left = self._members(pgid, box)
            for pid in left:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            if not left or time.monotonic() > deadline:
                return
            time.sleep(0.01)

    def run(self, argv: list[str], box: Path, *, reads: list[Path] | None = None,
            env: dict[str, str] | None = None, timeout: float | None = None) -> SandboxResult:  # fmt: skip
        """Run ``argv`` in box/tree. Nothing it started is left running when this returns
        (in bare-process mode: nothing that stayed in its process group)."""
        lim, reads = self.limits, list(reads or [])
        tool = shutil.which(argv[0]) if os.sep not in argv[0] else argv[0]
        if not tool:
            return SandboxResult(127, f"command not found: {argv[0]}", 0.0)
        argv = [os.path.abspath(tool) if os.path.isabs(tool) else tool, *argv[1:]]
        tmp = box / "tmp"
        clean = {
            "PATH": os.pathsep.join(dict.fromkeys([os.path.dirname(argv[0]) or "/usr/bin", "/usr/bin", "/bin"])),
            "HOME": str(tmp),
            "TMPDIR": str(tmp),
            "LANG": "en_US.UTF-8" if MAC else "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            **(env or {}),
        }
        if self.mode == "sandbox-exec":
            argv = ["/usr/bin/sandbox-exec", "-p", _seatbelt(box, reads), *argv]
        elif self.mode == "bwrap":
            argv = [shutil.which("bwrap") or "bwrap", *_bwrap(box, reads), *argv]
        rlimits = {"RLIMIT_CPU": lim.cpu_seconds, "RLIMIT_FSIZE": lim.file_mb << 20, "RLIMIT_CORE": 0}
        if MAC:
            # Counted per user, so this is only a backstop against a fork bomb between two polls.
            rlimits["RLIMIT_NPROC"] = len(_pids()) + lim.processes + 200
        else:
            rlimits["RLIMIT_AS"] = lim.memory_mb << 20

        older = frozenset(_pids())  # cannot be ours; skipping them keeps polling cheap
        start, limit = time.monotonic(), timeout or lim.timeout
        proc = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _LAUNCH, json.dumps(rlimits), *argv],
            cwd=box / "tree", env=clean, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, start_new_session=True,
        )  # fmt: skip
        tail, count = bytearray(), [0]

        def drain() -> None:
            assert proc.stdout
            while chunk := os.read(proc.stdout.fileno(), 65536):
                count[0] += len(chunk)
                tail.extend(chunk)
                del tail[:-200_000]

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        killed, timed_out = "", False
        try:
            while True:
                try:
                    proc.wait(POLL)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if time.monotonic() - start > limit:
                    killed, timed_out = f"timed out after {limit:g} s", True
                elif count[0] > lim.output_bytes:
                    killed = f"more than {lim.output_bytes} bytes of output"
                else:
                    pids = self._members(proc.pid, box, older)
                    if len(pids) > lim.processes:
                        killed = f"more than {lim.processes} processes"
                    elif sum(map(_rss, pids)) > lim.memory_mb << 20:
                        killed = f"more than {lim.memory_mb} MB of memory"
                if killed:
                    break
        finally:
            self._kill(proc.pid, box)
            proc.wait()
            reader.join(2)
        return SandboxResult(
            proc.returncode, tail.decode(errors="replace"), time.monotonic() - start, timed_out, killed
        )


def make_box(path: Path) -> Path:
    for d in (path / "tree", path / "tmp"):
        d.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def read_untrusted(path: Path, limit: int = 64 << 20) -> bytes | None:
    """Read a file that sandboxed code may have replaced with a link, a pipe or something huge."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        return f.read() if stat.S_ISREG(info.st_mode) and info.st_size <= limit else None
