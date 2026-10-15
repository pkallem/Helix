"""What an approval may claim, and which suspicions a run may close (finding 6 and the parts of 9 and 11 that need test runs)."""

from pathlib import Path

import pytest
from shopfiles import A, B, FILES, STOCK, by_hand, edit, on, start, unread

from helix.conflict.coverage import RULES
from helix.conflict.detector import DetectorConfig
from helix.core.models import Conflict, ConflictKind, ConflictStatus, ImpactItem, TxState, VerificationReport
from helix.transactions.manager import ManagerConfig
from helix.transactions.states import Validation
from helix.workspace import Workspace, WorkspaceConfig

S = TxState
BROKEN = {"shop/orders.py": "def place(items):\n    raise RuntimeError('broken')\n"}


def test_6_a_passing_suite_that_never_runs_the_change(ws):
    m = ws.manager
    tx = start(ws, "a", {**BROKEN, "tests/test_other.py": "def test_other():\n    assert True\n"})
    out = m.propose(tx.id)
    assert (out.state, out.evidence) == (S.APPROVED, "suite_only"), out.decision_reason
    assert "no passing test runs shop/orders.py::place" in out.decision_reason
    report = ws.store.get(Validation, tx.id).report_id
    assert m.propose(tx.id).evidence == "suite_only" and ws.store.get(Validation, tx.id).report_id == report  # kept, not redone
    # a rule that asks for tests is not satisfied by that, also when it comes after the approval
    by_hand(ws, {".helix.yml": "require_tests: true\n"})
    with pytest.raises(ValueError, match="no test of the change"):
        m.commit(tx.id)
    assert m.propose(tx.id).state == S.NEEDS_REVISION
    edit(tx, {"shop/orders.py": "def place(items):\n    return len(items) + 0\n",
              "tests/test_other.py": "from shop.orders import place\n\n\ndef test_other():\n    assert place([1]) == 1\n"})
    out = m.propose(tx.id)
    assert (out.state, out.evidence) == (S.APPROVED, "tested"), out.decision_reason


def test_6_a_skipped_test_is_no_evidence_and_documents_need_none(ws):
    by_hand(ws, {".helix.yml": "require_tests: true\n", "tests/test_orders.py":
                 "import pytest\nfrom shop.orders import place\n\n\n@pytest.mark.skip(reason='slow')\ndef test_place():\n    assert place([1]) == 1\n"})
    tx = start(ws, "a", BROKEN)
    out = ws.manager.propose(tx.id)
    assert out.state == S.NEEDS_REVISION and "shop/orders.py::place" in out.decision_reason
    doc = start(ws, "b", {"NOTES.md": "words\n"})  # no test can run that: approved, and it says what that rests on
    out = ws.manager.propose(doc.id)
    assert (out.state, out.evidence) == (S.APPROVED, "suite_only")
    assert ws.manager.commit(doc.id).state == S.COMMITTED


def test_6_a_constant_counts_when_its_user_runs(ws):
    by_hand(ws, {"shop/rate.py": "RATE = 2\n\n\ndef rate():\n    return RATE\n",
                 "tests/test_rate.py": "from shop.rate import rate\n\n\ndef test_rate():\n    assert rate() > 0\n"})
    tx = start(ws, "a", {"shop/rate.py": "RATE = 3\n\n\ndef rate():\n    return RATE\n"})
    out = ws.manager.propose(tx.id)
    assert (out.state, out.evidence) == (S.APPROVED, "tested"), out.decision_reason


ROOM = "from dataclasses import dataclass\n\n\n@dataclass\nclass Room:\n    # top\n    # top2\n    width: int = 1\n    # end\n    # end2\n"


def shifted(ws):
    """A inserts a field before ``width``, B passes the width by position, and no test calls B's code."""
    by_hand(ws, {"shop/room.py": ROOM})
    m = ws.manager
    a = start(ws, "a", {"shop/room.py": ROOM.replace("    # top\n", "    # top\n    colour: str = 'x'\n")})
    b = start(ws, "b", {"shop/hall.py": "from shop.room import Room\n\n\ndef hall():\n    return Room(3).width\n"})
    m.observe(a.id)
    m.observe(b.id)
    assert [c.status for c in m.conflicts(b.id)] == [ConflictStatus.SUSPECTED]
    assert m.propose(a.id).state == S.APPROVED and m.commit(a.id).state == S.COMMITTED
    return m, b


def test_6_pair_keeps_what_the_run_never_touched(repo):
    with Workspace(repo.root, WorkspaceConfig(manager=ManagerConfig(clearing_rule="pair"))) as ws:
        m, b = shifted(ws)
        out = m.propose(b.id)
        [c] = [c for c in m.conflicts(b.id) if c.status != ConflictStatus.RESOLVED]
        assert c.status in (ConflictStatus.SUSPECTED, ConflictStatus.UNVERIFIED)
        assert out.evidence != "tested" and "unconfirmed suspicion" in out.decision_reason
        assert "cleared" not in out.decision_reason
        assert [n for n in unread(ws, b) if n.conflict_id == c.id]  # the warning stays


def test_6_always_clears_it_but_says_that_nothing_ran_it(ws):
    assert ws.manager.config.clearing_rule == "always"
    m, b = shifted(ws)
    out = m.propose(b.id)
    [c] = [c for c in m.conflicts(b.id) if c.status != ConflictStatus.RESOLVED]
    assert (out.state, c.status) == (S.APPROVED, ConflictStatus.VERIFIED_COMPATIBLE)
    assert "1 suspicion(s) cleared, not exercised" in out.decision_reason and "shop/room.py::Room" in out.decision_reason
    # the rule for suspicions changes nothing about what the approval rests on
    assert out.evidence == "suite_only" and ws.store.get(Validation, b.id).unexercised == ["shop/hall.py::hall"]
    by_hand(ws, {".helix.yml": "require_tests: true\n"})
    with pytest.raises(ValueError, match="no test of the change"):
        m.commit(b.id)


def test_6_always_does_not_say_so_of_what_a_test_ran(ws):
    m, b = shifted(ws)
    # it runs the reader and accepts the old and the new width
    edit(b, {"tests/test_hall.py": "from shop.hall import hall\n\n\ndef test_hall():\n    assert hall() in (1, 3)\n"})
    out = m.propose(b.id)
    assert (out.state, out.evidence) == (S.APPROVED, "tested"), out.decision_reason
    assert "not exercised" not in out.decision_reason


def test_6_the_ablation_sets_the_rule():
    c = WorkspaceConfig.ablate("interaction_coverage").manager
    assert (c.clearing_rule, c.test_requests) == ("always", False)


def test_test_requests_are_refused():
    with pytest.raises(ValueError, match="designed but not built"):
        ManagerConfig(test_requests=True)


def test_an_unknown_rule_is_refused():
    with pytest.raises(ValueError, match="'pairs'.*always.*pair.*never"):
        ManagerConfig(clearing_rule="pairs")
    for rule in RULES:
        assert ManagerConfig(clearing_rule=rule).clearing_rule == rule


@pytest.mark.parametrize("least", [None, 0.05])
def test_every_reported_suspicion_gets_a_run(ws, monkeypatch, least):
    """Whatever the detector is configured to report is strong enough to be checked."""
    m = ws.manager
    if least is not None:
        ws.detector.config = DetectorConfig(min_risk=least)
    risk = ws.detector.config.min_risk
    a, b = start(ws, "a", STOCK), start(ws, "b", {"shop/x.py": "from shop.stock import count\n\n\ndef x():\n    return count('a')\n"})
    assert m.propose(a.id, verify=False).state == S.APPROVED

    def detect(t, peer, snaps):
        return [Conflict(id="cf_low", tx_a=a.id, tx_b=b.id, kind=ConflictKind.BEHAVIOR, risk=risk, symbols=["shop/stock.py::count"],
                         affected=[ImpactItem(symbol_id="shop/x.py::x", distance=1, confidence=1, path=["shop/x.py::x", "shop/stock.py::count"])])]

    monkeypatch.setattr(ws.detector, "detect", detect)
    m.propose(b.id)
    [pair] = [r for r in ws.store.all(VerificationReport) if set(r.tx_ids) == {a.id, b.id}]
    assert [i.changed_symbol for i in pair.interactions] == ["shop/stock.py::count"]


def test_9_the_peer_lands_during_the_pair_run(ws, monkeypatch):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    assert m.propose(a.id).state == S.APPROVED
    real = ws.verifier.verify_pair
    with Workspace(ws.root) as other:

        def verify_pair(*x, **k):
            r = real(*x, **k)
            assert other.manager.commit(a.id).state == S.COMMITTED
            return r

        monkeypatch.setattr(ws.verifier, "verify_pair", verify_pair)
        out = m.propose(b.id)
    assert out.state == S.NEEDS_REVISION and "currency" in out.decision_reason
    assert ws.store.get(Validation, b.id).waiting_on == []


def test_11_the_notice_of_an_own_failure(ws):
    m = ws.manager
    tx = start(ws, "a", {"shop/stock.py": "def count(sku):\n    return 99\n"})

    def own():
        return [n for n in unread(ws, tx) if "fails on its own" in n.message]

    assert m.propose(tx.id).state == S.NEEDS_REVISION and len(own()) == 1
    edit(tx, STOCK)
    assert m.propose(tx.id).state == S.APPROVED and own() == []
    edit(tx, {"shop/stock.py": "def count(sku):\n    return 98\n"})
    assert m.propose(tx.id).state == S.NEEDS_REVISION and len(own()) == 1
    m.acknowledge(own()[0].id)
    edit(tx, STOCK)
    assert m.propose(tx.id).state == S.APPROVED
    edit(tx, {"shop/stock.py": "def count(sku):\n    return 97\n"})
    assert m.propose(tx.id).state == S.NEEDS_REVISION and len(own()) == 1  # a second failure is news


def test_4_a_file_saved_while_the_tests_of_a_commit_run(ws, monkeypatch):
    m, tx = ws.manager, start(ws, "a", STOCK)
    assert m.propose(tx.id).state == S.APPROVED
    by_hand(ws, {"NOTES.md": "x"})
    real = ws.verifier.verify_against
    monkeypatch.setattr(ws.verifier, "verify_against", lambda *a, **k: (edit(tx, {"shop/later.py": "LATER = 1\n"}), real(*a, **k))[1])
    with pytest.raises(ValueError, match="changed after it was approved"):
        m.commit(tx.id)
    assert m.get(tx.id).state == S.ACTIVE and "shop/later.py" not in on(ws)
    out = m.propose(tx.id)
    assert out.state == S.APPROVED and "shop/later.py" in ws.git.ls_tree(out.head_commit) and "shop/stock.py" in FILES


MOMENTS = ["before snapshot_worktree", "after snapshot_worktree", "before verify_pair", "after verify_pair", "before _announce",
           "before _subject", "before _has_code"]


@pytest.mark.parametrize("approved", [True, False], ids=["approved", "at work"])
@pytest.mark.parametrize("moment", MOMENTS)
def test_the_peer_lands_while_it_is_looked_at(ws, monkeypatch, moment, approved):
    """The pilot run of dotenv-bare-keys: side B failed with "the worktree of tx_... is gone", which was side A's, just
    landed. Whatever B is doing with A at that moment, B gets a decision, against the trunk with A on it."""
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.observe(a.id)
    if approved:
        assert m.propose(a.id, verify=False).state == S.APPROVED
    when, name = moment.split()
    owner = {"snapshot_worktree": ws.engine, "verify_pair": ws.verifier}.get(name, m)
    real, landed = getattr(owner, name), []
    with Workspace(ws.root) as other:

        def land():
            if not landed:
                landed.append(1)
                other.manager.propose(a.id, verify=False)
                assert other.manager.commit(a.id).state == S.COMMITTED

        def call(*x, **k):
            if when == "before":
                land()
            out = real(*x, **k)
            if when == "after":
                land()
            return out

        monkeypatch.setattr(owner, name, call)
        out = m.propose(b.id)
        monkeypatch.undo()
        if not landed:  # an approved peer is read from its commit
            assert approved and name == "snapshot_worktree"
            return
    assert out.state == S.NEEDS_REVISION and "currency" in out.decision_reason
    assert ws.store.get(Validation, b.id).waiting_on == []
    assert (Path(b.worktree) / "shop/orders.py").read_text() == B["shop/orders.py"]
