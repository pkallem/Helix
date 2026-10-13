"""Pytest plugin injected into the sandboxed run. It has no dependency on helix.

Reads its plan from $HELIX_PLAN: which tests to keep, extra files to collect, whether to trace.
JUnit is only written when pytest ends normally, so progress is also logged as it happens; that is what
tells us which test was running when a run was killed.
"""

import dis
import json
import os
import sys
import threading
from fnmatch import fnmatch
from pathlib import Path

import pytest

with open(os.environ["HELIX_PLAN"], encoding="utf-8") as _f:
    PLAN = json.load(_f)
ROOT = os.path.realpath(PLAN["root"]) + os.sep


def _log(**record):
    with open(PLAN["progress"], "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # The same examples in every variant; otherwise luck could look like a regression.
    if getattr(config.option, "hypothesis_seed", 0) is None:
        config.option.hypothesis_seed = "0"


@pytest.hookimpl(tryfirst=True)
def pytest_collection(session):
    config = session.config
    config.args.extend(PLAN["extra"])
    if not PLAN.get("added"):
        return None
    # A file named on the command line is collected even if --ignore or collect_ignore exclude it.
    targets = PLAN["select"]
    excluded = {t for t in targets if _excluded(session, t)}
    _log(facts={"excluded": sorted(excluded)})
    if len(excluded) < len(targets):
        config.args[:] = [a for a in config.args if a.removeprefix("./") not in excluded]
        return None
    session.items = []  # without arguments pytest would collect everything
    session.testscollected = 0
    return True


def _excluded(session, target):
    """Would pytest leave the file out if it came across it while walking the tree?"""
    config, path = session.config, Path(PLAN["root"])
    for part in Path(target).parts:
        parent, path = path, path / part
        if session.gethookproxy(parent).pytest_ignore_collect(collection_path=path, config=config):
            usual = path.is_dir() and "norecursedirs" not in config.inicfg
            if not (usual and any(fnmatch(part, p) for p in config.getini("norecursedirs"))):
                return True  # by the repository's choice, not by pytest's default
    return False


_deselected: set = set()


def pytest_deselected(items):
    if PLAN.get("added"):
        _deselected.update(i.nodeid.split("::")[0] for i in items)
        _log(facts={"deselected": sorted(_deselected)})


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    select = PLAN["select"]
    if select is None:
        return
    exact, extra = set(select), {os.path.basename(p) for p in PLAN["extra"]}

    def wanted(node_id):
        if node_id in exact or node_id.split("::")[0] in extra:
            return True
        return any(node_id.startswith((s + "::", s + "[", s.rstrip("/") + "/")) for s in select)

    keep = [i for i in items if wanted(i.nodeid)]
    config.hook.pytest_deselected(items=[i for i in items if not wanted(i.nodeid)])
    items[:] = keep


def pytest_collection_finish(session):
    _flush_shared()
    _flush_calls()
    _log(collected=[i.nodeid for i in session.items])
    names = ("python_files", "python_functions", "python_classes", "testpaths")
    _log(facts={n: [str(x) for x in session.config.getini(n)] for n in names})


def pytest_runtest_logstart(nodeid, location):
    _log(start=nodeid)
    if _covering and (_hit or _maybe):  # happened outside any test, for example on import
        _log(pairs="", hit=[], maybe=sorted(_hit | _maybe))
        _hit.clear()
        _maybe.clear()
    _test[0] = nodeid
    _began.clear()
    _lines.clear()
    _switch(nodeid)


def pytest_runtest_logfinish(nodeid, location):
    if _covering:
        _log(cover=nodeid, symbols=sorted(_seen.pop(nodeid, ())), opaque=nodeid in _opaque)
        _log(pairs=nodeid, hit=sorted(_hit), maybe=sorted(_maybe - _hit), lines=[[p, sorted(x)] for p, x in _lines.items()])
        _lines.clear()
        _test[0] = None
        _hit.clear()
        _maybe.clear()
        _switch("")
        _flush_shared()
        _flush_calls()


def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        _log(done=report.nodeid, outcome=report.outcome, seconds=report.duration)


# ------------------------------------------------------------------------------ tracing

_edges: set = set()
_known: dict = {}


def _symbol(code):
    """path::Qual.name of a repository function, the path for module code, None for anything else."""
    if code not in _known:
        path = os.path.realpath(code.co_filename)
        # "<frozen os>" and "<string>" are not files; realpath would place them in the working directory
        inside = path.startswith(ROOT) and not code.co_filename.startswith("<") and "site-packages" not in path and "node_modules" not in path
        name = getattr(code, "co_qualname", code.co_name)
        parts = []
        for part in name.split("."):
            if part.startswith("<") and part != "<locals>":
                break  # lambdas and comprehensions count as the function around them
            if part != "<locals>":
                parts.append(part)
        rel = path[len(ROOT):].replace(os.sep, "/")
        _known[code] = (rel + "::" + ".".join(parts) if parts else rel) if inside else None
    return _known[code]


def _record(frame):
    code = frame.f_code
    if not code.co_flags & 1:  # module and class bodies run on import; that is not a call
        return
    callee = _symbol(code)
    if callee is None:
        return
    caller = frame.f_back
    while caller is not None:  # look through library frames, such as a decorator or functools
        module = caller.f_globals.get("__name__", "")
        if module.startswith(("_pytest", "pluggy", "pytest")):
            return
        source = _symbol(caller.f_code)
        if source is not None:
            if source != callee or caller.f_code is code:
                _edges.add((source, callee))
            return
        caller = caller.f_back


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    # Python code still runs while the interpreter shuts down, when our globals are already gone.
    mon = getattr(sys, "monitoring", None)
    for tool in range(6) if mon else ():
        if mon.get_tool(tool) == "helix":
            mon.set_events(tool, 0)


def _free_tool():
    mon = getattr(sys, "monitoring", None)
    return next((i for i in (4, 3, mon.PROFILER_ID) if mon.get_tool(i) is None), None) if mon else None


def _start_trace():
    tool = _free_tool()
    if tool is not None:
        mon = sys.monitoring
        mon.use_tool_id(tool, "helix")

        def on_start(code, offset):
            if _symbol(code) is None:
                return mon.DISABLE
            _record(sys._getframe(1))

        mon.register_callback(tool, mon.events.PY_START, on_start)
        mon.set_events(tool, mon.events.PY_START)
        return

    def on_event(frame, event, arg):
        if event == "call":
            _record(frame)

    threading.setprofile(on_event)
    sys.setprofile(on_event)


if PLAN.get("trace"):
    _start_trace()


# ------------------------------------------------------------- coverage: test -> functions
#
# Each function is seen once per test and then switched off until the next one starts, which keeps this
# cheap. The key says whom an execution counts for: a test, a test file (class and module fixtures), or ""
# for everybody (session fixtures, and whatever runs while a module is being imported).

_covering = False
_seen: dict = {}
_opaque: set = set()  # keys that started another process, whose work we cannot see
_key = [""]


def _switch(key):
    global _now
    if _covering and key != _key[0]:
        _key[0] = key
        _left.clear()
        if CALLS:
            _now = _calls.setdefault(key, set())
        sys.monitoring.restart_events()


# ------------------------------------------------------------- calls: caller -> callee
#
# Written to a file of its own, one line per test, so a run that is killed keeps what it saw and a file that
# grows too large costs nothing but the calls. A function that has just started tells us its caller. After
# a number of starts without a caller that is new in this test, it is switched off until the next test; a caller
# that shows up later than that is missed. The first test that runs a function looks at more of its starts.

CALLS = PLAN.get("calls")
SAMPLES = PLAN.get("samples") or 8
FIRST = PLAN.get("first") or 200  # the same for the first test that runs the function, and for imports
CALLS_BYTES = 32 << 20
_left: dict = {}  # code -> starts still to look at
_calls: dict = {}  # key, as for coverage -> {(code of the caller, code of the callee)}
_met: set = set()  # code that some test has run
_now: set = _calls.setdefault("", set())
_pair_ids: dict = {}
_written = [0]
RETURNS = PLAN.get("returns") or 24  # of one function that are looked at in the whole run
_returned: dict = {}  # code -> returns looked at
_types: list = []  # not yet written: [function or class, attribute or "", function that ran, "inst" or "cls", class]
_types_known: set = set()
_class_ids: dict = {}  # id of a class -> (the class, its name in the repository or None)
_FUNCTION = type(_log)
_bases_of = type.__dict__["__mro__"].__get__
_body_of = type.__dict__["__dict__"].__get__


def _class_id(cls):
    """path::Qual.name of a class, or of its first base if it was made at run time. Runs no code of the class."""
    known = _class_ids.get(id(cls))
    if known is None:
        found = None
        for c in _bases_of(cls):
            name, body = c.__qualname__, _body_of(c)
            for f in list(body.values()):
                f = getattr(f, "__func__", f) if type(f) in (staticmethod, classmethod) else f.fget if type(f) is property else f
                if type(f) is _FUNCTION and f.__code__.co_qualname.rpartition(".")[0] == name and (found := _symbol(f.__code__)):
                    found = found.rpartition(".")[0]
                    break
            if found is None and type(module := body.get("__module__")) is str:  # no function of its own
                module = sys.modules.get(module)
                path = os.path.realpath(getattr(module, "__file__", None) or "")
                if path.startswith(ROOT) and "site-packages" not in path:
                    at = module
                    for part in name.split("."):
                        at = getattr(at, "__dict__", {}).get(part)
                    found = path[len(ROOT):].replace(os.sep, "/") + "::" + name if at is c else None
            if found:
                break
        if len(_class_ids) > 20_000:
            _class_ids.clear()
        known = _class_ids[id(cls)] = cls, found  # the class is kept, so that its id stays its own
    return known[1]


def _note_type(owner, name, by, value):
    is_class = isinstance(value, type)
    cls = _class_id(value if is_class else type(value))
    fact = (owner, name, "cls" if is_class else "inst", cls)
    if cls is not None and fact not in _types_known and len(_types_known) < 50_000:
        _types_known.add(fact)
        _types.append((owner, name, by, *fact[2:]))


def _look_at_return(code, value, n):
    """Which class of this repository a function returned, and which ones the object it worked on holds."""
    symbol = _symbol(code)
    if value is not None:
        _note_type(symbol, "", symbol, value)
    if n < 8 and code.co_argcount and "." in symbol.partition("::")[2]:
        this = sys._getframe(2).f_locals.get(code.co_varnames[0])
        is_class = isinstance(this, type)
        owner = _class_id(this if is_class else type(this))
        if owner is not None:
            held = _body_of(this) if is_class else object.__getattribute__(this, "__dict__")
            for name, x in list(held.items())[:60] if is_class or type(held) is dict else ():
                if type(name) is str and type(x) not in (_FUNCTION, staticmethod, classmethod, property):
                    _note_type(owner, name, symbol, x)


def _caller(code, frame):
    """The code that caused a function to start, looking through library frames. None if that cannot be told."""
    up, direct = frame.f_back, True
    for _ in range(40):
        if up is None:
            return None
        by = up.f_code
        if _symbol(by) is not None:
            break
        if up.f_globals.get("__name__", "").startswith(("_pytest", "pluggy", "pytest", "unittest")):
            return None
        up, direct = up.f_back, False
    else:
        return None
    if code.co_flags & 0x2A0:
        # A generator or coroutine starts when it is first resumed, perhaps not by the one who called it.
        name = code.co_name
        if not (direct and name.startswith("__")) and name not in by.co_names + by.co_varnames + by.co_freevars + by.co_cellvars:
            return None
    return by


def _flush_calls():
    if not CALLS:
        return
    lines = []
    for key in list(_calls):
        new, seen = [], set()
        for a, b in _calls[key]:
            pair = _symbol(a), _symbol(b)
            if pair[0] == pair[1]:
                continue
            if pair not in _pair_ids:
                _pair_ids[pair] = len(_pair_ids)
                new.append([_pair_ids[pair], *pair])
            seen.add(_pair_ids[pair])
        _calls[key].clear()
        if key != _key[0]:
            del _calls[key]
        if seen:
            lines.append(json.dumps({"test": key if "::" in key else "", "new": new, "calls": sorted(seen)}) + "\n")
    if _types:
        lines.append(json.dumps({"types": _types}) + "\n")
        _types.clear()
    _written[0] += sum(map(len, lines))
    if lines and _written[0] <= CALLS_BYTES:
        with open(CALLS, "a", encoding="utf-8") as f:
            f.writelines(lines)


def _flush_shared():
    for key in [k for k in _seen if "::" not in k]:
        _log(shared=key, symbols=sorted(_seen.pop(key)), opaque=key in _opaque)


def _importing(frame):
    while frame is not None:
        code = frame.f_code
        if code.co_name == "<module>" and _symbol(code) is not None:
            return True
        frame = frame.f_back
    return False


# ------------------------------------------------------------- interactions: reader -> changed symbol

WATCH = PLAN.get("watch") or []
_test = [None]
_hit: set = set()  # pairs seen in the current test
_maybe: set = set()  # pairs that may have happened where we cannot tell who caused it
_began: set = set()  # pairs whose reader started in the current test
_shared: set = set()  # pairs whose reader started in a shared fixture; its products outlive the test
_readers: dict = {}  # pair -> code objects of the reader
_sites: dict = {}  # (code, offset) -> pairs
_lines: dict = {}  # pair -> changed lines of the changed symbol that ran below the reader in the current test
_wanted_lines: dict = {}  # code -> [(pair, changed lines)]


def _within(symbol, owner):
    return symbol is not None and (symbol == owner or symbol.startswith(owner + "."))


def _spawner(pair, scheduled):
    """Did the reader create the asyncio task we are in? None if there is no way to tell."""
    asyncio = sys.modules.get("asyncio")
    try:
        task = asyncio.current_task() if asyncio else None
    except RuntimeError:
        task = None
    if task is None:
        return None if scheduled else False  # a callback given to the event loop
    origin = getattr(task.get_coro(), "cr_origin", None)
    if origin is None:
        return None
    for filename, line, function in origin:
        for code in _readers.get(pair, ()):
            last = max((x[2] or 0 for x in code.co_lines()), default=0)
            if filename == code.co_filename and function == code.co_name and code.co_firstlineno <= line <= last:
                return True
    # Only a task made directly by the test has its whole history here. One made by another task has not.
    files = [f.replace("\\", "/") for f, _, _ in origin]
    direct = any("/_pytest/" in f for f in files) and not any(f.endswith("asyncio/events.py") for f in files)
    return False if direct else None


def _below(pair, frame):
    """Is this frame running on behalf of the pair's reader? None if there is no way to tell."""
    w = WATCH[pair]
    if w["reader"] == w["changed"]:
        return True
    up, scheduled = frame.f_back, False
    while up is not None:
        if _within(_symbol(up.f_code), w["reader"]):
            return True
        scheduled |= up.f_code.co_filename.endswith("asyncio/events.py")
        up = up.f_back
    return _spawner(pair, scheduled)


def _interactions(code, symbol, frame):
    """Called when a function starts. True if we want to hear about this code again."""
    keep = False
    for pair, w in enumerate(WATCH):
        if _within(symbol, w["reader"]):
            _began.add(pair)
            if _key[0] != _test[0]:
                _shared.add(pair)
            _readers.setdefault(pair, set()).add(code)
            keep = True
        if w["kind"] != "function" or symbol != w["changed"] or code.co_name.startswith("<"):
            continue
        keep = True
        if pair in _hit or (pair not in _began and pair not in _shared):
            continue
        made = _below(pair, frame)
        if made:
            _hit.add(pair)
        elif made is None or threading.current_thread() is not threading.main_thread() or code.co_flags & 0x2A0:
            # Another thread, or a generator or coroutine that the reader may have created and handed on.
            _maybe.add(pair)
    return keep


def _codes(code):
    todo = [code]
    while todo:
        code = todo.pop()
        todo += [c for c in code.co_consts if hasattr(c, "co_code")]
        yield code


def _runnable(code):
    """Lines for which running this function can raise a LINE event.

    co_lines also has the line of the ``def`` or its decorator, which belongs to the function's prologue: the
    interpreter reports nothing for that, nor for the instructions that end a loop."""
    lines, started = set(), False
    for ins in dis.get_instructions(code):
        if ins.opname == "RESUME":
            started = True
        elif started and ins.positions.lineno and not ins.opname.startswith(("END_", "POP_ITER")):
            lines.add(ins.positions.lineno)
    return lines


def _prepare(module_code, path):
    """Switch on what is to be observed inside functions, before any function of the module has run.

    To observe something else, such as returned values (PY_RETURN) or exceptions (RAISE, PY_UNWIND) of the
    changed symbol, add the event for its code object here and a callback next to ``on_line``; ``_below``
    says whether it happened on behalf of the reader."""
    events = sys.monitoring.events
    local = {}  # code -> events; set_local_events replaces, so they are collected first
    changed = [(p, w) for p, w in enumerate(WATCH) if w["lines"] and w["changed"].split("::")[0] == path]
    for code in _codes(module_code) if changed else ():
        own = _runnable(code)
        for pair, w in changed:
            if _within(_symbol(code), w["changed"]) and own & set(w["lines"]):
                _wanted_lines.setdefault(code, []).append((pair, own & set(w["lines"])))
                local[code] = events.LINE
                _log(executable=pair, lines=sorted(own & set(w["lines"])))
    _find_values(module_code, path, local)
    for code, mask in local.items():
        sys.monitoring.set_local_events(_tool[0], code, mask | sys.monitoring.get_local_events(_tool[0], code))


def _find_values(module_code, path, local):
    """Find the instructions that load a watched name."""
    wanted = {}
    for pair, w in enumerate(WATCH):
        if w["kind"] != "function" and w["reader"].split("::")[0] == path:
            for site in w["sites"]:
                wanted.setdefault((tuple(site), "CALL" if w["kind"] == "class" else "LOAD_"), []).append(pair)
    found = set()
    for code in _codes(module_code) if wanted else ():
        for ins in dis.get_instructions(code):
            p = ins.positions
            for start in ("CALL", "LOAD_"):
                at = (p.lineno, p.end_lineno, p.col_offset, p.end_col_offset), start
                if ins.opname.startswith(start) and at in wanted:
                    for pair in wanted[at]:
                        if _within(_symbol(code), WATCH[pair]["reader"]):
                            _sites.setdefault((code, ins.offset), []).append(pair)
                            found.add((pair, at))
                            local[code] = local.get(code, 0) | sys.monitoring.events.INSTRUCTION
    for pair in {p for pairs in wanted.values() for p in pairs}:
        _log(located=pair, sites=len({at for p, at in found if p == pair}))


_tool = [None]


def _start_coverage():
    global _covering
    tool = _free_tool()
    if tool is None:
        return
    _covering = True
    _tool[0] = tool
    if WATCH:
        sys.set_coroutine_origin_tracking_depth(200)
    mon = sys.monitoring
    mon.use_tool_id(tool, "helix")

    def on_start(code, offset):
        left = _left.get(code) if CALLS else None
        if left is not None:  # seen in this test already, so only the caller can be news
            frame = sys._getframe(1)
            up = frame.f_back
            if up is not None and (up.f_code, code) in _now:
                fresh = False
            else:
                by = _caller(code, frame)
                fresh = by is not None and (by, code) not in _now
                if fresh:
                    _now.add((by, code))
            left = _left[code] = max(left, SAMPLES) if fresh else left - 1
            if WATCH and _interactions(code, _symbol(code), frame) or left > 0:
                return None
            return mon.DISABLE
        symbol = _symbol(code)
        if symbol is not None and code.co_flags & 1:
            frame = sys._getframe(1)
            _seen.setdefault("" if _importing(frame) else _key[0], set()).add(symbol)
            keep = WATCH and _interactions(code, symbol, frame)
            if CALLS and code.co_name[0] != "<":  # a lambda counts as the function around it, which did not start
                by = _caller(code, frame)
                if by is not None:
                    _now.add((by, code))
                _left[code] = SAMPLES if code in _met else FIRST
                if _key[0]:
                    _met.add(code)
                keep = True
            if keep:
                return None
        elif code.co_name == "start" and code.co_filename.endswith("multiprocessing/process.py"):
            _opaque.add(_key[0])
        return mon.DISABLE

    def on_return(code, offset, value):
        n = _returned[code] = _returned.get(code, 0) + 1
        try:
            _look_at_return(code, value, n)
        except Exception:  # an object that does not let itself be looked at
            pass
        if n >= RETURNS:  # for good; DISABLE would last until the next test
            mon.set_local_events(tool, code, mon.get_local_events(tool, code) & ~mon.events.PY_RETURN)

    def on_module(code):
        """Switch on the functions of one module before it runs. Events for all code would make each test pay
        for everything that pytest and the libraries execute."""
        path = _symbol(code) if code.co_name == "<module>" else None
        if path is None and not code.co_filename.endswith("multiprocessing/process.py"):
            return
        for c in _codes(code):
            if c.co_flags & 1 and (path is not None or c.co_name == "start"):
                # What a lambda returns is not what the function around it returns.
                returns = CALLS and path is not None and not c.co_flags & 0x2A0 and c.co_name[0] != "<"
                mon.set_local_events(tool, c, mon.events.PY_START | (mon.events.PY_RETURN if returns else 0))
        if WATCH and path is not None:
            _prepare(code, path)

    def on_instruction(code, offset):
        _hit.update(_sites.get((code, offset), ()))
        return mon.DISABLE

    def on_line(code, line):
        waiting = False
        for pair, lines in _wanted_lines.get(code, ()):
            if line in lines and line not in _lines.setdefault(pair, set()):
                if (pair in _began or pair in _shared) and _below(pair, sys._getframe(1)):
                    _lines[pair].add(line)
                else:
                    waiting = True  # it may still run on behalf of the reader later in this test
        return None if waiting else mon.DISABLE

    mon.register_callback(tool, mon.events.INSTRUCTION, on_instruction)
    mon.register_callback(tool, mon.events.LINE, on_line)

    if CALLS:
        mon.register_callback(tool, mon.events.PY_RETURN, on_return)

    def on_audit(event, args):
        if event == "exec":  # how every import runs a module
            if hasattr(args[0], "co_code"):
                try:
                    on_module(args[0])
                except ValueError:  # our tool id was released, because the interpreter is shutting down
                    pass
        elif event in ("subprocess.Popen", "os.fork", "os.forkpty", "os.posix_spawn", "os.exec", "os.system"):
            _opaque.add(_key[0])
            _seen.setdefault(_key[0], set())

    mon.register_callback(tool, mon.events.PY_START, on_start)
    loaded = getattr(sys.modules.get("multiprocessing.process"), "BaseProcess", None)
    if loaded is not None:
        mon.set_local_events(tool, loaded.start.__code__, mon.events.PY_START)
    sys.addaudithook(on_audit)


if PLAN.get("cover"):
    _start_coverage()


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    before, scope = _key[0], str(fixturedef.scope)
    if scope != "function":
        _switch("" if scope in ("session", "package") else before.split("::")[0])
    yield
    if scope != "function":
        _switch(before)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    # The last test of a class or module also tears down what its neighbours used.
    shared = nextitem is None or nextitem.parent is not item.parent
    if shared:
        _switch(item.nodeid.split("::")[0])
    yield


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session):
    if _covering:
        _flush_calls()
    if PLAN.get("trace"):
        with open(PLAN["trace"], "w", encoding="utf-8") as f:
            json.dump(sorted(_edges), f)
