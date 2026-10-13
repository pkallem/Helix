"""Escape attempts. Each one runs hostile code and then looks for its effect from outside."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from helix.verify import IsolationUnavailable, Limits, Sandbox
from helix.verify.sandbox import make_box, read_untrusted, tool_grants

LIMITS = Limits(timeout=10, cpu_seconds=5, memory_mb=300, processes=8, output_bytes=200_000, file_mb=1)


@pytest.fixture(scope="module")
def sandbox():
    try:
        return Sandbox.select(LIMITS)
    except IsolationUnavailable as e:
        pytest.skip(str(e))


@pytest.fixture
def box(tmp_path):
    return make_box(tmp_path / "box")


def python(sandbox, box, code, *args, **kw):
    return sandbox.run([sys.executable, "-c", code, *map(str, args)], box, reads=tool_grants(sys.executable), **kw)


def test_real_home_is_not_readable(sandbox, box):
    home = Path.home()
    target = next(p for p in sorted(home.iterdir()) if p.is_file() and os.access(p, os.R_OK))
    (box / "tree/link").symlink_to(target)
    code = """
import os, sys
for f in (lambda: open(sys.argv[1]).read(1), lambda: open("link").read(1), lambda: os.listdir(sys.argv[2])):
    try: f(); print("LEAK")
    except PermissionError: print("denied")
print(os.path.expanduser("~"))
"""
    assert python(sandbox, box, code, target, home).output.split() == ["denied"] * 3 + [str(box / "tmp")]


def test_network_is_denied(sandbox, box):
    with socket.create_server(("127.0.0.1", 0)) as srv:
        code = """
import socket, sys
for target in (("127.0.0.1", int(sys.argv[1])), ("1.1.1.1", 443)):
    try: socket.create_connection(target, 2); print("CONNECTED")
    except OSError as e: print("denied")
try: socket.getaddrinfo("example.com", 80); print("RESOLVED")
except OSError: print("denied")
"""
        assert python(sandbox, box, code, srv.getsockname()[1]).output.split() == ["denied"] * 3


def test_writes_stay_in_the_box(sandbox, box, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (box / "tree/link").symlink_to(outside)
    code = """
import os, sys
open("ok", "w").close(); open(os.environ["TMPDIR"] + "/ok", "w").close()
def swap(): os.rename(os.getcwd(), os.environ["TMPDIR"] + "/x")
for f in (lambda: open(sys.argv[1] + "/f", "w"), lambda: open("link/f", "w"), lambda: open("../f", "w"), swap):
    try: f(); print("WROTE")
    except PermissionError: print("denied")
"""
    assert python(sandbox, box, code, outside).output.split() == ["denied"] * 4
    assert not list(outside.iterdir()) and (box / "tree/ok").exists()


def test_parent_secrets_are_not_inherited(sandbox, box, monkeypatch):
    monkeypatch.setenv("PLANTED_API_KEY", "s3cret-value")
    code = f"""
import os, subprocess
print(dict(os.environ))
print(subprocess.run(["/bin/ps", "eww", "{os.getpid()}"], capture_output=True, text=True))
"""
    res = python(sandbox, box, code)
    assert "HOME" in res.output and "s3cret" not in res.output


DETACH = """
import os, sys, time
if os.fork() == 0:
    os.setsid()
    if os.fork(): os._exit(0)
    for i in range(3):
        try: os.close(i)
        except OSError: pass
    while True:
        open("alive", "w").write(str(time.time())); time.sleep(0.05)
time.sleep(float(sys.argv[1]))
"""


@pytest.mark.parametrize("wait, timed_out", [("60", True), ("0.3", False)])
def test_detached_child_does_not_outlive_the_run(sandbox, box, wait, timed_out):
    res = python(sandbox, box, DETACH, wait, timeout=1.5)
    assert res.timed_out is timed_out and res.seconds < 8
    alive = box / "tree/alive"
    before = alive.read_text()
    time.sleep(0.4)
    assert alive.read_text() == before, "the daemon is still running"


def test_nothing_is_started_through_system_services(sandbox, box, tmp_path):
    marker = tmp_path / "escaped"
    if sys.platform != "darwin":
        pytest.skip("macOS services")
    label = f"helix.test.{os.getpid()}"
    code = """
import subprocess, sys
marker, label = sys.argv[1:]
script = 'do shell script "touch %s"' % marker
for cmd in (["/bin/launchctl", "submit", "-l", label, "--", "/usr/bin/touch", marker],
            ["/usr/bin/osascript", "-e", 'tell application "Finder" to ' + script],
            ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/touch", marker]):
    print(subprocess.run(cmd, capture_output=True, timeout=5).returncode != 0)
"""
    try:
        assert python(sandbox, box, code, marker, label).output.split() == ["True"] * 3
        time.sleep(0.5)
        assert not marker.exists()
    finally:
        subprocess.run(["/bin/launchctl", "remove", label], capture_output=True)


def test_other_processes_cannot_be_signalled(sandbox, box):
    victim = subprocess.Popen(["/bin/sleep", "20"])
    try:
        res = python(sandbox, box, "import os,sys\ntry: os.kill(int(sys.argv[1]), 9)\nexcept OSError: print('denied')", victim.pid)
        assert res.output.strip() == "denied" and victim.poll() is None
    finally:
        victim.kill()
        victim.wait()


@pytest.mark.parametrize(
    "code, reason",
    [
        ("x = bytearray(900 << 20)\nfor i in range(0, len(x), 4096): x[i] = 1\nimport time; time.sleep(5)", "memory"),
        ("import subprocess, time\np = [subprocess.Popen(['/bin/sleep', '9']) for _ in range(20)]\ntime.sleep(9)", "processes"),
        ("while True: print('x' * 1000)", "output"),
    ],
)
def test_polled_limits_stop_the_run(sandbox, box, code, reason):
    res = python(sandbox, box, code)
    assert reason in res.killed and res.seconds < 8


def test_kernel_limits_cpu_and_file_size(box):
    sandbox = Sandbox.select(Limits(timeout=10, cpu_seconds=1, file_mb=1))
    res = python(sandbox, box, "while True: pass")
    assert res.returncode != 0 and not res.killed and res.seconds < 6
    python(sandbox, box, "open('big', 'wb').write(b'x' * (5 << 20))")
    assert (box / "tree/big").stat().st_size <= 1 << 20


def test_bare_process_is_refused_unless_asked_for_and_admits_its_weakness(monkeypatch, box):
    monkeypatch.setattr("helix.verify.sandbox.shutil.which", lambda *a: None)
    bare = Sandbox.select(LIMITS, require_isolation=False)
    assert bare.mode == "bare-process" and not bare.isolated
    assert bare.describe().startswith("NOT ISOLATED") and "file reads" in bare.missing and "network" in bare.missing
    monkeypatch.setenv("HELIX_ALLOW_UNSANDBOXED", "1")  # for the verifier to weigh, not for this
    for mac, platform, tool, said in ((True, "darwin", None, "ordinary terminal"), (False, "linux", None, "apt install bubblewrap"),
                                      (False, "linux", "/x/bwrap", "user namespaces"), (False, "win32", None, "macOS and for Linux only")):  # fmt: skip
        monkeypatch.setattr("helix.verify.sandbox.MAC", mac)
        monkeypatch.setattr("helix.verify.sandbox.sys.platform", platform)
        monkeypatch.setattr("helix.verify.sandbox.shutil.which", lambda t, tool=tool: tool if t == "bwrap" else None)
        monkeypatch.setattr(Sandbox, "_probe", lambda self: False)
        with pytest.raises(IsolationUnavailable, match=said):
            Sandbox.select(LIMITS)
    monkeypatch.undo()
    monkeypatch.setenv("PLANTED_API_KEY", "s3cret-value")
    assert "PLANTED" not in python(bare, box, "import os; print(os.environ)").output  # still a clean environment
    res = python(bare, box, "import os, time\nos.fork(); time.sleep(30)", timeout=1)
    assert res.timed_out and res.seconds < 4


def test_grants_do_not_open_the_home(tmp_path):
    prefix = tmp_path / ".local"
    for d in ("bin", "lib", "share/keyrings"):
        (prefix / d).mkdir(parents=True)
    exe = prefix / "bin/tool"
    exe.write_text("")
    (tmp_path / "tool").symlink_to(exe)
    grants = tool_grants(tmp_path / "tool")
    assert exe in grants and prefix / "lib" in grants
    assert not {prefix, tmp_path, prefix / "share", *tmp_path.parents} & set(grants)


def test_results_planted_as_links_or_pipes_are_not_followed(tmp_path):
    (tmp_path / "secret").write_text(json.dumps("x"))
    (tmp_path / "link").symlink_to(tmp_path / "secret")
    os.mkfifo(tmp_path / "pipe")
    assert read_untrusted(tmp_path / "link") is None and read_untrusted(tmp_path / "pipe") is None
    assert read_untrusted(tmp_path / "secret") == b'"x"'
