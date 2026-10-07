import pytest

from helix.core.gitio import GitError
from helix.history.machine import TimeMachine

PRICE = """
    def total(items):
        out = 0
        for i in items:
            if i.price > 0:
                out += i.price * i.count
        return out
"""


def test_empty_repo(repo):
    m = repo.machine()
    assert m.timeline() == [] and m.co_change() == [] and m.hotspots() == [] and m.track("a.py::f") == []
    d = m.drift()
    assert d["points"] == [] and d["mode"] == "coupling" and not d["truncated"]


def test_not_a_repository(tmp_path):
    with pytest.raises(GitError):
        TimeMachine(tmp_path, None, None)


def test_timeline_counts_bounds_and_cache(repo):
    repo.commit("add", {"a.py": PRICE})
    repo.commit("break it", {"a.py": PRICE.replace("(items)", "(items, currency)")})
    repo.commit("docs", {"README.md": "hi"})
    m = repo.machine()
    rows = m.timeline()
    assert [r["subject"] for r in rows] == ["docs", "break it", "add"]
    assert rows[1]["changes"].get("signature") == 1 and rows[1]["breaking"] == 1
    assert rows[2]["changes"]["added"] >= 1 and rows[2]["complexity"] >= 3
    assert not any(r["truncated"] for r in rows)
    short = m.timeline(limit=2)
    assert [r["truncated"] for r in short] == [False, True]

    def boom(*a, **k):
        raise AssertionError("should come from the cache")

    m.engine.snapshot = m.engine.diff = boom
    assert m.timeline() == rows


def test_timeline_time_budget_is_reported_not_hidden(repo):
    for i in range(3):
        repo.commit(f"c{i}", {"a.py": f"x = {i}\n"})
    m = repo.machine()
    assert [r["analyzed"] for r in m.timeline(budget_s=0)] == [True, False, False]
    assert all(r["analyzed"] for r in m.timeline())


def test_track_across_rename_and_move(repo):
    first = repo.commit("add total", {"shop/price.py": PRICE})
    repo.commit("noise", {"other.py": "x = 1\n"})
    repo.commit("rename function", {"shop/price.py": PRICE.replace("total", "order_total")})
    moved = repo.commit("move file", move=[("shop/price.py", "billing/price.py")])
    body = PRICE.replace("total", "order_total").replace("> 0", ">= 0")
    last = repo.commit("change body", {"billing/price.py": body})
    rows = repo.machine().track("billing/price.py::order_total")
    assert [r["subject"] for r in rows] == ["change body", "move file", "rename function", "add total"]
    assert rows[0]["changes"] == ["body"] and rows[0]["sha"] == last
    assert rows[1]["sha"] == moved and "moved" in rows[1]["changes"]
    assert rows[1]["previous_id"] == "shop/price.py::order_total"
    assert "renamed" in rows[2]["changes"] and rows[2]["previous_id"] == "shop/price.py::total"
    assert rows[3]["sha"] == first and rows[3]["changes"] == ["added"] and rows[3]["symbol_id"] == "shop/price.py::total"


def test_track_method_through_class_rename(repo):
    src = """
        class Cart:
            def add(self, item, count=1):
                for _ in range(count):
                    self.items.append(item)
                return len(self.items)
    """
    repo.commit("add", {"c.py": src})
    repo.commit("rename class", {"c.py": src.replace("Cart", "Basket")})
    rows = repo.machine().track("c.py::Basket.add")
    assert [(r["subject"], r["symbol_id"]) for r in rows] == [("rename class", "c.py::Basket.add"), ("add", "c.py::Cart.add")]


def test_track_deleted_symbol_truncation_and_unknown(repo):
    repo.commit("add", {"a.py": PRICE})
    repo.commit("delete", {"a.py": "x = 1\n"})
    for i in range(4):
        repo.commit(f"noise {i}", {"b.py": f"y = {i}\n"})
    m = repo.machine()
    rows = m.track("a.py::total")
    assert [(r["subject"], r["changes"]) for r in rows] == [("delete", ["removed"]), ("add", ["added"])]
    cut = m.track("a.py::x", limit=2)
    assert cut[-1]["truncated"] and cut[-1]["changes"] == ["history_truncated"]
    assert m.track("a.py::never") == []


def test_track_attributes_change_to_the_branch_commit_not_the_merge(repo):
    repo.commit("base", {"a.py": PRICE, "b.py": "x = 1\n"})
    repo.git.run("checkout", "-qb", "side")
    side = repo.commit("side edit", {"a.py": PRICE.replace("> 0", "> 1")})
    repo.git.run("checkout", "-q", "main")
    repo.commit("main edit", {"b.py": "x = 2\n"})
    repo.git.run("merge", "-q", "--no-ff", "-m", "merge", "side")
    m = repo.machine()
    assert [r["subject"] for r in m.track("a.py::total")] == ["side edit", "base"]
    assert m.track("a.py::total")[0]["sha"] == side
    assert m.timeline()[0]["merge"] and not m.timeline()[0]["changes"].get("body")


def test_co_change_follows_renames_and_skips_bulk(repo):
    repo.commit("import", {f"f{i}.py": "x = 0\n" for i in range(40)})
    for i in range(1, 4):
        repo.commit(f"pair {i}", {"f0.py": f"x = {i}\n", "f1.py": f"x = {i}\n"})
    repo.commit("rename", move=[("f1.py", "g1.py")])
    repo.commit("pair 4", {"f0.py": "x = 9\n", "g1.py": "x = 9\n"})
    repo.commit("alone", {"f2.py": "x = 5\n"})
    edges = repo.machine().co_change(min_support=3)
    assert {(e.src, e.dst) for e in edges} == {("f0.py", "g1.py"), ("g1.py", "f0.py")}
    ab = next(e for e in edges if e.src == "f0.py")
    ba = next(e for e in edges if e.src == "g1.py")
    assert (ab.attrs["support"], ab.confidence, ba.confidence) == (4, 1.0, 0.8)  # the rename touched g1 alone
    assert ab.attrs["lift"] == pytest.approx(4 * 6 / (4 * 5)) and ab.attrs["bulk_commits_skipped"] == 1
    assert repo.machine().co_change(min_support=3, limit_commits=5)[0].attrs["truncated"]


def test_hotspots_need_both_churn_and_complexity(repo):
    branchy = "def f(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(8))
    repo.commit("add", {"hot.py": branchy, "calm.py": branchy, "plain.py": "def g():\n    return 0\n"})
    for i in range(4):
        repo.commit(f"edit {i}", {"hot.py": branchy + f"    return -{i}\n", "plain.py": f"def g():\n    return {i}\n"})
    rows = repo.machine().hotspots()
    assert rows[0]["path"] == "hot.py" and rows[0]["churn"] == 5
    assert rows[0]["score"] == rows[0]["churn"] * rows[0]["complexity"]
    assert {r["path"] for r in rows} == {"hot.py", "calm.py", "plain.py"}


RULES = """
    architecture:
      layers:
        - {name: api, paths: ["api/**"], may_depend_on: [core]}
        - {name: core, paths: ["core/**"], may_depend_on: []}
"""


def test_drift_dates_the_violation_and_its_removal(repo):
    clean = {"api/__init__.py": "", "core/__init__.py": "", "core/m.py": "def load():\n    return 1\n",
             "api/r.py": "from core.m import load\n\n\ndef show():\n    return load()\n"}
    repo.commit("clean", {**clean, ".helix.yml": RULES})
    bad = repo.commit("shortcut", {"core/n.py": "from api.r import show\n\n\ndef run():\n    return show()\n"})
    m = repo.machine()
    d = m.drift()
    assert d["mode"] == "rules" and [v["key"] for v in d["current"]] == ["core/n.py -> api/r.py"]
    assert [x["sha"] for x in d["introduced"]] == [bad]
    repo.commit("fix", {"core/n.py": "def run():\n    return 1\n"})
    d = m.drift()
    assert d["current"] == [] and [x["subject"] for x in d["resolved"]] == ["fix"]
    assert [p["violations"] for p in d["points"]] == [0, 1, 0]
    assert m.drift(limit=1)["truncated"] and m.drift(limit=1)["introduced"] == []


def test_drift_without_rules_reports_coupling(repo):
    repo.commit("one", {"a.py": "def f():\n    return 1\n", "b.py": "def g():\n    return 2\n"})
    repo.commit("two", {"b.py": "from a import f\n\n\ndef g():\n    return f()\n"})
    d = repo.machine().drift()
    assert d["mode"] == "coupling" and d["trend"]["coupling"]["change"] > 0


def test_suspects_rank_the_dependency_change_first(repo):
    files = {
        "tax.py": "def rate(region):\n    return 0.2\n",
        "price.py": "from tax import rate\n\n\ndef total(x):\n    return x * (1 + rate('uk'))\n",
        "log.py": "def log(m):\n    return m\n",
        "test_price.py": "from price import total\n\n\ndef test_total():\n    assert total(10) == 12\n",
    }
    good = repo.commit("base", files)
    repo.commit("logging", {"log.py": "def log(m):\n    return m + '!'\n"})
    culprit = repo.commit("tweak", {"tax.py": "def rate(region):\n    return 0.25\n"})
    repo.commit("readme", {"README.md": "x"})
    m = repo.machine()
    rows = m.suspects("test_price.py::test_total", good, "HEAD")
    assert [r["rank"] for r in rows] == [1, 2, 3] and rows[0]["sha"] == culprit
    assert rows[0]["touched"][0]["symbol_id"] == "tax.py::rate" and rows[0]["touched"][0]["distance"] == 2
    assert rows[1]["score"] == rows[2]["score"] == 0 and "ranking" in rows[0]["note"].lower()
    assert m.suspects("total", good, "HEAD")[0]["touched"][0]["distance"] == 1
    with pytest.raises(ValueError):
        m.suspects("nope", good, "HEAD")


def test_suspects_see_a_renamed_dependency_and_a_combining_merge(repo):
    tax = "def rate(region):\n    base = 0.2\n    extra = 0.01 if region == 'x' else 0\n    return base + extra\n"
    price = "from tax import rate\n\n\ndef total(x):\n    return fee(x) * (1 + rate('uk'))\n\n\ndef fee(x):\n    return x\n"
    good = repo.commit("base", {"tax.py": tax, "price.py": price})
    early = repo.commit("body", {"tax.py": tax.replace("0.01", "0.02")})
    repo.commit("rename", {"tax.py": tax.replace("0.01", "0.02").replace("rate", "vat"),
                           "price.py": price.replace("rate", "vat")})
    rows = repo.machine().suspects("price.py::total", good, "HEAD")
    assert next(r for r in rows if r["sha"] == early)["score"] > 0.2
    repo.git.run("checkout", "-qb", "side")
    repo.commit("side", {"tax.py": tax.replace("0.01", "0.03").replace("rate", "vat")})
    repo.git.run("checkout", "-q", "main")
    repo.commit("main", {"price.py": price.replace("rate", "vat").replace("return x\n", "return x + 1\n")})
    repo.git.run("merge", "-q", "--no-ff", "-m", "merge", "side")
    merge = next(r for r in repo.machine().suspects("price.py::total", good, "HEAD") if r["subject"] == "merge")
    assert merge["score"] >= 0.5 and "combining" in " ".join(merge["reasons"])


def test_time_budgets_shorten_results_visibly_and_resume(repo):
    good = repo.commit("add", {"a.py": PRICE})
    for i in range(1, 4):
        repo.commit(f"c{i}", {"a.py": PRICE.replace("> 0", f"> {i}")})
    m = repo.machine()
    assert m.drift(budget_s=0)["truncated"] and m.drift(budget_s=0)["commits_analyzed"] == 1
    assert m.track("a.py::total", budget_s=-1)[-1]["truncated"]
    assert [r["analyzed"] for r in m.suspects("total", good, "HEAD", budget_s=-1)] == [True, False, False]
    full = m.track("a.py::total")
    assert len(full) == 4 and m.track("a.py::total", budget_s=-1) == full  # served from the cache


def shallow(repo, tmp_path_factory, depth):
    """A clone holding only the newest ``depth`` commits, like most CI checkouts."""
    from helix.core.store import Store
    from helix.genome.engine import GenomeEngine

    path = tmp_path_factory.mktemp("clone") / "c"
    repo.git.run("clone", "-q", "--depth", str(depth), f"file://{repo.root}", str(path))
    store = Store()
    return TimeMachine(path, store, GenomeEngine(path, store))


def test_shallow_clone_does_not_invent_an_origin(repo, tmp_path_factory):
    first = repo.commit("add", {"a.py": PRICE, "b.py": "y = 0\n"})
    for i in range(5):
        repo.commit(f"noise {i}", {"b.py": f"y = {i + 1}\n"})
    edit = repo.commit("edit", {"a.py": PRICE.replace("> 0", "> 1")})
    m = shallow(repo, tmp_path_factory, 3)
    rows = m.track("a.py::total")
    assert [r["changes"] for r in rows] == [["body"], ["history_truncated"]] and rows[0]["sha"] == edit
    assert rows[-1]["truncated"] and "origin unknown" in rows[-1]["detail"] and rows[-1]["sha"] != first
    [never] = m.track("a.py::nope")
    assert never["changes"] == ["history_truncated"] and "whether it ever existed is unknown" in never["detail"]
    edge = m.timeline()[-1]
    assert edge["boundary"] and not edge["analyzed"] and "changes" not in edge and edge["coupling"] is not None
    assert m.co_change(min_support=1) == [] and m.drift()["truncated"]
    # An origin inside the clone is still an origin.
    repo.commit("late", {"c.py": PRICE})
    rows = shallow(repo, tmp_path_factory, 2).track("c.py::total")
    assert [r["changes"] for r in rows] == [["added"]] and not rows[0]["truncated"]


def test_shallow_boundary_is_not_a_suspect(repo, tmp_path_factory):
    repo.commit("base", {"a.py": PRICE})
    repo.git.run("checkout", "-qb", "side")
    repo.commit("side", {"b.py": "y = 1\n"})
    repo.git.run("checkout", "-q", "main")
    repo.commit("main", {"c.py": "z = 1\n"})
    repo.git.run("merge", "-q", "--no-ff", "-m", "merge", "side")
    rows = shallow(repo, tmp_path_factory, 2).suspects("a.py::total", "HEAD^1", "HEAD")
    side = next(r for r in rows if r["subject"] == "side")
    assert side["score"] == 0 and not side["analyzed"] and "shallow" in side["reasons"][0]


def test_deleted_before_the_limit_differs_from_never_existed(repo):
    repo.commit("add", {"a.py": PRICE, "keep.py": PRICE, "b.py": "y = 0\n"})
    gone = repo.commit("delete", delete=["a.py"])
    inner = repo.commit("delete inner", {"keep.py": "x = 1\n"})
    for i in range(5):
        repo.commit(f"noise {i}", {"b.py": f"y = {i + 1}\n"})
    m = repo.machine()
    for sid, sha in (("a.py::total", gone), ("a.py", gone), ("keep.py::total", inner)):
        rows = m.track(sid, limit=3)
        assert [r["changes"] for r in rows] == [["removed"], ["history_truncated"]]
        assert rows[0]["sha"] == sha and rows[1]["truncated"]
        assert [r["changes"] for r in m.track(sid)][-1] == ["added"]
    assert m.track("a.py::never", limit=3) == [] == m.track("nowhere.py::f", limit=3)
    assert "whether it ever existed is unknown" in m.track("keep.py::total", limit=3, max_analyzed=0)[-1]["detail"]


def test_restored_symbol_keeps_its_earlier_life(repo):
    repo.commit("add", {"a.py": PRICE})
    repo.commit("delete", delete=["a.py"])
    repo.commit("restore", {"a.py": PRICE})
    for sid in ("a.py", "a.py::total"):
        rows = repo.machine().track(sid)
        assert [r["subject"] for r in rows] == ["restore", "delete", "add"] and not any(r["truncated"] for r in rows)


def test_container_history_includes_its_members(repo):
    src = "class A:\n    def f(self):\n        return 1\n\n\ndef g():\n    return 1\n"
    repo.commit("add", {"a.py": src})
    repo.commit("method", {"a.py": src.replace("return 1\n\n", "return 2\n\n")})
    repo.commit("function", {"a.py": src.replace("return 1", "return 2")})
    m = repo.machine()
    assert [r["subject"] for r in m.track("a.py")] == ["function", "method", "add"]
    assert "a.py::g" in m.track("a.py")[0]["detail"]
    assert [r["subject"] for r in m.track("a.py::A")] == ["method", "add"]


def test_a_commit_made_during_an_operation_does_not_disturb_it(repo):
    """Git is asked several times per operation. All answers must be about the commit it started from."""
    for i in range(3):
        repo.commit(f"pair {i}", {"a.py": PRICE.replace("> 0", f"> {i}"), "b.py": f"y = {i}\n"})
    operations = {
        "timeline": lambda m: [r["subject"] for r in m.timeline()],
        "co_change": lambda m: [e.attrs["commits_considered"] for e in m.co_change()],
        "hotspots": lambda m: [(r["path"], r["complexity"]) for r in m.hotspots()],
        "drift": lambda m: [p["subject"] for p in m.drift()["points"]],
        "track": lambda m: [r["subject"] for r in m.track("a.py::total")],
    }
    for name, run in operations.items():
        expected, m = run(repo.machine()), repo.machine()
        log, moved = m.git.log, []

        def log_after_a_commit(*args, _log=log, _moved=moved, _name=name, **kw):
            if not _moved:  # after rev-list, before log
                _moved.append(repo.commit(f"during {_name}", {
                    "a.py": PRICE + f"    # {_name}\n\n\ndef late_{_name}(x):\n    return 1 if x else 2\n"}))
            return _log(*args, **kw)

        m.git.log = log_after_a_commit
        assert run(m) == expected, name
        assert moved and repo.git.head() == moved[0]
