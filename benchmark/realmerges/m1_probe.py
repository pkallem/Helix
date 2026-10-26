"""Pytest plugin for study M1, run inside the sandbox. Modes: plain (outcomes only), select (leaves out the tests whose result is carried), record.

Recording says for every test which functions of the repository ran, which modules were loaded and by whom, which files were opened
or directories listed, and whether another process was started. What ran is kept under a key: the test, a shared fixture, the collection
of a file, "" for the session, "mod|path" for the import of a module and "cache|symbol" for work whose result may outlive the test.
"""

import json
import os
import sys

import pytest

TMP, ROOT = os.environ["TMPDIR"], os.path.realpath(os.getcwd()) + os.sep
PLAN = json.load(open(os.path.join(TMP, "m1-plan.json")))
MODE = PLAN["mode"]
OUT = open(os.path.join(TMP, "m1-out.jsonl"), "w", encoding="utf-8")
RANK = {"passed": 1, "skipped": 0, "failed": 2, "error": 3}
state: dict = {}


def put(*row):
    OUT.write(json.dumps(row) + "\n")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if getattr(config.option, "hypothesis_seed", 0) is None:
        config.option.hypothesis_seed = "0"


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    if MODE == "select":
        skip = set(PLAN["skip"])
        items[:] = [i for i in items if i.nodeid not in skip]


@pytest.hookimpl(tryfirst=True)
def pytest_ignore_collect(collection_path):
    """Collect as the full suite does, but only what is asked for: a file, all in a directory, and the way there."""
    if MODE == "select":
        path = os.path.realpath(collection_path)[len(ROOT):]
        if path and not any(path == f or path.startswith(f + "/") or f.startswith(path + "/") for f in PLAN["files"]):
            return True
    return None


def pytest_collectreport(report):
    if report.failed:
        put("result", report.nodeid, "error")


def pytest_runtest_logreport(report):
    now = "error" if report.failed and report.when != "call" else report.outcome
    if RANK[now] >= RANK.get(state.get(report.nodeid), -1) or now == "skipped":
        state[report.nodeid] = now


def pytest_runtest_logfinish(nodeid, location):
    put("result", nodeid, state.pop(nodeid, "none"))


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    put("finished")
    OUT.flush()


if MODE == "record":
    mon = sys.monitoring
    TOOL = next(i for i in (4, 3, mon.PROFILER_ID) if mon.get_tool(i) is None)
    START = mon.events.PY_START | mon.events.PY_RESUME
    CACHING = {tuple(x) for x in PLAN["caching"]}
    keys = [""]
    ran: dict = {}  # key -> symbols
    more: dict = {}  # key -> {(kind, value)}
    symbols: dict = {}  # code -> (path, name) or None
    imports = [False]  # may a repository module be on its way in?
    stack: list = []  # caching functions at work
    runs: dict = {}
    position = [-1]
    LIMIT = 20000

    def symbol(code):
        """(path, name of the outermost function), (path, "") for module or class code, None outside the repository."""
        if code not in symbols:
            name = code.co_filename
            path = os.path.realpath(name) if not name.startswith("<") else ""
            if path.startswith(ROOT) and "site-packages" not in path:
                parts = []
                for part in code.co_qualname.split("."):
                    if part.startswith("<"):
                        break
                    parts.append(part)
                symbols[code] = path[len(ROOT):], ".".join(parts) if code.co_flags & 1 else ""
            else:
                symbols[code] = None
        return symbols[code]

    def loading(frame):
        """The innermost repository module that is being imported."""
        while frame is not None:
            if frame.f_code.co_name == "<module>" and (s := symbol(frame.f_code)):
                return s[0]
            frame = frame.f_back
        return None

    def where(frame):
        if imports[0] and (path := loading(frame)):
            return "mod|" + path
        return keys[-1]

    def note(frame, kind, value):
        more.setdefault(where(frame), set()).add((kind, value))

    def switch(key):
        if keys[-1] != key:
            keys[-1] = key
            if not key.startswith("collect|") and key:
                imports[0] = False
            mon.restart_events()

    def on_start(code, offset):
        s = symbol(code)
        if s is None or not s[1]:
            return mon.DISABLE
        ran.setdefault(where(sys._getframe(1)), set()).add(s)
        if s in CACHING and not code.co_flags & 0x2A0 and "<" not in code.co_qualname:
            n = runs[s] = runs.get(s, 0) + 1
            if n <= LIMIT:
                stack.append(code)
                keys.append("cache|" + s[0] + "|" + s[1])
                mon.restart_events()
                return None
        return mon.DISABLE

    def on_end(code, offset, value):
        if code in stack:
            while stack and stack.pop() is not code:
                keys.pop()
            keys.pop()
            mon.restart_events()

    def codes(code):
        yield code
        for c in code.co_consts:
            if hasattr(c, "co_code"):
                yield from codes(c)

    def on_module(code):
        s = symbol(code) if code.co_name == "<module>" else None
        if s is None:
            return
        frame = sys._getframe(2)
        by, files, f = loading(frame), set(), frame
        while f is not None and not f.f_globals.get("__name__", "").startswith(("_pytest", "pluggy")):
            if t := symbol(f.f_code):
                files.add(t[0])
            f = f.f_back
        put("load", s[0], by, keys[-1] if len(keys) == 1 or not keys[-1].startswith("cache|") else keys[0], position[0], sorted(files))
        note(frame, "loaded", s[0])
        imports[0] = True
        mon.restart_events()
        for c in codes(code):
            if c.co_flags & 1:
                caches = symbol(c) in CACHING and "<" not in c.co_qualname and not c.co_flags & 0x2A0
                mon.set_local_events(TOOL, c, START | (mon.events.PY_RETURN if caches else 0))

    def ours(frame, imported):
        """Did code of the repository, and not pytest or an import statement, cause this?"""
        while frame is not None:
            code = frame.f_code
            if imported and code.co_filename.startswith("<frozen importlib"):
                return False
            if symbol(code) is not None:
                return True
            if frame.f_globals.get("__name__", "").startswith(("_pytest", "pluggy")):
                return False
            frame = frame.f_back
        return False

    QUIET = {"uname", "ldconfig", "sw_vers", "file"}
    CHILD = {"subprocess.Popen", "os.fork", "os.forkpty", "os.posix_spawn", "os.exec", "os.system"}
    WANT = {"exec", "open", "os.listdir", "os.scandir", "import", "sqlite3.connect"} | CHILD

    def on_audit(event, args):
        if event not in WANT:
            return
        try:
            if event == "exec":
                if hasattr(args[0], "co_code"):
                    on_module(args[0])
            elif event == "import":
                note(sys._getframe(1), "name", str(args[0]))
            elif event in CHILD:
                if event != "subprocess.Popen" or os.path.basename(str(args[0])) not in QUIET:
                    note(sys._getframe(1), "child", event)
            else:
                path = args[0]
                if path is None:
                    path = "."
                if isinstance(path, (str, bytes, os.PathLike)):
                    path = os.path.realpath(os.fsdecode(path))
                    if (path + os.sep).startswith(ROOT) and "__pycache__" not in path and ours(sys._getframe(1), event in ("os.listdir", "os.scandir") or path.endswith(".py")):
                        note(sys._getframe(1), "open" if event in ("open", "sqlite3.connect") else "list", path[len(ROOT):])
        except (ValueError, AttributeError, TypeError):  # at shutdown
            pass

    mon.use_tool_id(TOOL, "m1")
    mon.register_callback(TOOL, mon.events.PY_START, on_start)
    mon.register_callback(TOOL, mon.events.PY_RESUME, on_start)
    mon.register_callback(TOOL, mon.events.PY_RETURN, on_end)
    mon.register_callback(TOOL, mon.events.PY_UNWIND, on_end)
    mon.set_events(TOOL, mon.events.PY_UNWIND if CACHING else 0)
    sys.addaudithook(on_audit)

    def relative(path):
        path = os.path.realpath(path)
        return path[len(ROOT):] if path.startswith(ROOT) else ""

    @pytest.hookimpl(wrapper=True)
    def pytest_make_collect_report(collector):
        path = getattr(collector, "path", None)
        file = relative(path) if path is not None and os.path.isfile(path) else ""
        before = keys[-1]
        switch("collect|" + file if file else "")
        try:
            return (yield)
        finally:
            switch(before)

    def shared(item):
        out = []
        for name, defs in getattr(getattr(item, "_fixtureinfo", None), "name2fixturedefs", {}).items():
            out += [f"fix|{d.baseid}|{name}" for d in defs if str(d.scope) != "function"]
        return out

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_fixture_setup(fixturedef, request):
        before, scope = keys[-1], str(fixturedef.scope)
        if scope != "function":
            switch(f"fix|{fixturedef.baseid}|{fixturedef.argname}")
        try:
            return (yield)
        finally:
            switch(before)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_protocol(item, nextitem):
        position[0] += 1
        del keys[1:], stack[:]
        switch("test|" + item.nodeid)
        try:
            return (yield)
        finally:
            del keys[1:], stack[:]
            put("test", item.nodeid, position[0], shared(item), "octest" in type(item).__name__)
            switch("")

    @pytest.hookimpl(trylast=True)
    def pytest_collection_finish(session):
        put("collected", [i.nodeid for i in session.items])

    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionfinish(session):
        mon.set_events(TOOL, 0)
        number, table = {}, []
        for names in ran.values():
            for s in names:
                if s not in number:
                    number[s] = len(table)
                    table.append(s)
        put("symbols", table)
        for key in ran.keys() | more.keys():
            put("ran", key, sorted(number[s] for s in ran.get(key, ())), sorted(more.get(key, ())))
        put("hot", [s for s, n in runs.items() if n > LIMIT])
