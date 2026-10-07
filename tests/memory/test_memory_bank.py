import pytest

from helix.core.models import Evidence, MemoryEntry, MemoryKind
from helix.memory.store import MemoryBank
from helix.memory.text import bm25, tokenize

SRC = """
    from tax import rate


    def total(items):
        out = 0
        for i in items:
            out += i.price * i.count
        return out * (1 + rate("uk"))
"""
TAX = "def rate(region):\n    return 0.2\n"


@pytest.fixture
def bank(repo):
    repo.commit("base", {"price.py": SRC, "tax.py": TAX})
    return MemoryBank(repo.store, repo.engine())


def entry(title="Totals include tax", symbols=("price.py::total",), **kw):
    kw.setdefault("evidence", [Evidence(kind="commit", ref="HEAD")])
    kw.setdefault("body", "The total is gross, callers must not add tax again.")
    return MemoryEntry(kind=MemoryKind.CONSTRAINT, title=title, symbols=dict.fromkeys(symbols, ""), **kw)


def test_evidence_is_mandatory_and_checked(bank):
    for bad in ([], [Evidence(kind="commit", ref=" ")], [Evidence(kind="commit", ref="feedface" * 5)]):
        with pytest.raises(ValueError):
            bank.add(entry(evidence=bad))
    with pytest.raises(ValueError):
        bank.add(entry(symbols=["price.py::nope"]))
    assert bank.query() == []


def test_add_records_fingerprints_and_commit(bank, repo):
    e = bank.add(entry())
    node = bank.engine.snapshot("HEAD").nodes["price.py::total"]
    assert e.symbols == {"price.py::total": f"{node.sig_hash}:{node.body_hash}"} and e.commit == repo.git.head()
    assert bank.refresh(bank.engine.snapshot("HEAD")) == []


@pytest.mark.parametrize("path, text, status, words", [
    ("price.py", SRC.replace("(items)", "(items, region)"), "stale", "interface of price.py::total"),
    ("price.py", SRC.replace("out = 0", "out = 1"), "suspect", "body of price.py::total"),
    ("price.py", SRC.replace("def total", "def gross_total"), "stale", "renamed or moved to price.py::gross_total"),
    ("price.py", "x = 1\n", "stale", "no longer exists"),
    ("tax.py", TAX.replace("0.2", "0.3"), "suspect", "depends on tax.py::rate, whose body changed"),
    ("price.py", SRC.replace("out = 0", "out = 0  # start"), "fresh", ""),
])
def test_refresh(bank, repo, path, text, status, words):
    e = bank.add(entry())
    repo.commit("change", {path: text})
    changed = bank.refresh(bank.engine.snapshot("HEAD"))
    assert [c.id for c in changed] == ([e.id] if status != "fresh" else [])
    now = bank.query(include_stale=True)[0]
    assert now.status == status and words in now.stale_reason and now.last_checked
    assert bank.refresh(bank.engine.snapshot("HEAD")) == []  # reports transitions only
    assert len(bank.query()) == (status != "stale")
    repo.git.run("revert", "--no-edit", "HEAD")
    bank.refresh(bank.engine.snapshot("HEAD"))
    assert bank.query()[0].status == "fresh"


def test_moved_file_names_the_new_location(bank, repo):
    bank.add(entry())
    repo.commit("move", move=[("price.py", "shop/price.py")])
    assert "shop/price.py::total" in bank.refresh(bank.engine.snapshot("HEAD"))[0].stale_reason


def test_query_order_reaffirm_and_retire(bank, repo):
    about = bank.add(entry("Unrelated wording", body="Nothing in common."))
    text = bank.add(entry("Region codes", symbols=[], body="Tax regions are lowercase ISO codes."))
    bank.add(entry("Logging", symbols=[], body="Use structured logs."))
    assert [e.id for e in bank.query("tax region", ["price.py::total"])] == [about.id, text.id]
    assert [e.id for e in bank.query(symbols=["price.py"])] == [about.id]  # the file contains the symbol
    assert bank.query("zebra") == []

    repo.commit("change", {"price.py": SRC.replace("(items)", "(items, region)")})
    snap = bank.engine.snapshot("HEAD")
    bank.refresh(snap)
    assert about.id not in {e.id for e in bank.query()}
    with pytest.raises(ValueError):
        bank.reaffirm(about.id, snap, Evidence(kind="human", ref=""))
    assert bank.reaffirm(about.id, snap, Evidence(kind="human", ref="review")).status == "fresh"
    assert bank.refresh(snap) == []

    bank.retire(about.id, "superseded")
    bank.refresh(snap)
    assert about.id not in {e.id for e in bank.query(include_stale=True)}
    with pytest.raises(KeyError):
        bank.retire("mem_missing", "x")


def test_empty_repo_allows_only_symbol_free_memories(repo):
    bank = MemoryBank(repo.store, repo.engine())
    with pytest.raises(ValueError):
        bank.add(entry(evidence=[Evidence(kind="human", ref="kickoff")]))
    assert bank.add(entry(symbols=[], evidence=[Evidence(kind="human", ref="kickoff")])).commit == ""


def test_text_ranking():
    assert tokenize("getUserName get_user_name HTTPServer") == [
        "get", "user", "name", "get", "user", "name", "http", "server"]
    scores = bm25("refund orders", [tokenize("refunds an order"), tokenize("order list"), tokenize("nothing")])
    assert scores[0] > scores[1] > scores[2] == 0
    assert bm25("", [["a"]]) == [0.0] and bm25("x", []) == []


BOX = """
    LIMIT = 3


    class Box:
        def put(self, x):
            return x

        def take(self):
            return LIMIT


    def outer():
        def inner():
            return 1
        return inner
"""


@pytest.mark.parametrize("symbol", ["pkg/box.py", "pkg/box.py::Box", "pkg"])
@pytest.mark.parametrize("old, new, member, words", [
    ("return x", "return -x", "Box.put", "the body of"),
    ("(self, x)", "(self, x, y)", "Box.put", "the interface of"),
    ("        def take(self):\n            return LIMIT\n", "", "Box.take", "no longer exists"),
    ("def take(self):", "def peek(self):\n            return 0\n\n        def take(self):", "Box.peek", "was added"),
])
def test_a_container_is_not_fresh_when_a_member_changed(repo, symbol, old, new, member, words):
    repo.commit("base", {"pkg/box.py": BOX})
    bank = MemoryBank(repo.store, repo.engine())
    e = bank.add(entry(symbols=[symbol]))
    assert e.status == "fresh"
    assert old in BOX
    repo.commit("change", {"pkg/box.py": BOX.replace(old, new)})
    [changed] = bank.refresh(bank.engine.snapshot("HEAD"))
    assert changed.status == "suspect"
    if symbol == "pkg":  # one combined fingerprint per file
        assert "pkg/box.py changed" in changed.stale_reason
    else:
        assert f"pkg/box.py::{member}" in changed.stale_reason and words in changed.stale_reason
    assert bank.reaffirm(e.id, bank.engine.snapshot("HEAD"), Evidence(kind="human", ref="review")).status == "fresh"


def test_nested_function_and_formatting(repo):
    repo.commit("base", {"box.py": BOX})
    bank = MemoryBank(repo.store, repo.engine())
    bank.add(entry(symbols=["box.py::outer"]))
    bank.add(entry(symbols=["box.py"]))
    repo.commit("comment", {"box.py": BOX.replace("return x\n", "return x  # as is\n")})
    assert bank.refresh(bank.engine.snapshot("HEAD")) == []
    repo.commit("inner", {"box.py": BOX.replace("return 1", "return 2")})
    assert all("box.py::outer.inner" in e.stale_reason for e in bank.refresh(bank.engine.snapshot("HEAD")))
    assert {e.status for e in bank.query()} == {"suspect"}


@pytest.mark.parametrize("baseline", [None, {}])
def test_entries_from_before_member_fingerprints_are_suspect(bank, baseline):
    from helix.memory.store import MemoryBaseline

    e = bank.add(entry())
    bank.store.delete(MemoryBaseline, e.id)
    if baseline is not None:  # the old format had dependencies only
        bank.store.put(MemoryBaseline.model_validate({"id": e.id, "deps": {}}))
    snap = bank.engine.snapshot("HEAD")
    [old] = bank.refresh(snap)
    assert old.status == "suspect" and "before the members of price.py::total were recorded" in old.stale_reason
    assert bank.reaffirm(e.id, snap, Evidence(kind="human", ref="review")).status == "fresh"


def test_outdated_fingerprints_are_noticed_when_adding(bank):
    e = entry()
    e.symbols["price.py::total"] = "0:0"
    assert bank.add(e).status == "stale"


def test_a_repointed_import_is_noticed(repo):
    src = "from v1 import calc\n\n\ndef f():\n    return calc(1)\n"
    repo.commit("base", {"v1.py": "def calc(x):\n    return x\n", "v2.py": "def calc(x):\n    return -x\n", "a.py": src})
    bank = MemoryBank(repo.store, repo.engine())
    bank.add(entry(symbols=["a.py::f"]))
    bank.add(entry(symbols=["a.py"]))
    repo.commit("repoint", {"a.py": src.replace("v1", "v2")})
    function, file = bank.refresh(bank.engine.snapshot("HEAD"))
    assert function.status == file.status == "suspect"
    assert "no longer uses v1.py::calc" in function.stale_reason and "a.py (imports) changed" in file.stale_reason


def test_evidence_and_entry_name_one_fixed_commit(bank, repo):
    first, take = repo.git.head(), bank.engine.snapshot

    def snapshot_then_commit(ref="HEAD"):
        snap = take(ref)
        repo.commit("meanwhile", {"other.py": "x = 1\n"})
        return snap

    bank.engine.snapshot = snapshot_then_commit
    given = entry()
    e = bank.add(given)
    assert e.commit == first == e.evidence[0].ref != repo.git.head()
    assert given.evidence[0].ref == "HEAD"  # the caller's object is left alone
