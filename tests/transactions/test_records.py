"""What clients read instead of private functions and wording: ``rests_on``, ``cleared``, ``first_seen_by``, adopted orders."""

import json

import pytest
from shopfiles import B, STOCK, by_hand, edit, start
from test_digest import CENTS, USER

from helix.core.models import Conflict, ConflictStatus, ScheduledTask, SchedulePlan, TxState
from helix.transactions import manager as module
from helix.transactions.basis import Basis, changes_code
from helix.transactions.states import ScheduleOrder, Validation

S, C = TxState, ConflictStatus


@pytest.mark.parametrize("files, code", [({"README.md": "x"}, False), ({"docs/a.rst": "x", "LICENSE": "y"}, False), ({"db/one.sql": "select 1;"}, True),
                                         ({"settings.toml": "a = 1"}, True), ({"prices.csv": "1,2"}, True), ({"notes.txt": "x"}, True),
                                         ({"README.md": "x", "shop/new.py": "x = 1\n"}, True)])
def test_what_counts_as_code(ws, files, code):
    m = ws.manager
    tx = start(ws, "a", files)
    basis = m.rests_on(tx, None)
    assert (basis.evidence, basis.has_code, basis.lacks_tests) == ("untested", code, code)


def test_documents_pass_where_tests_are_required_and_nothing_else_does(ws):
    by_hand(ws, {".helix.yml": "require_tests: true\n"})
    m = ws.manager
    doc, conf = start(ws, "a", {"README.md": "x"}), start(ws, "b", {"settings.toml": "a = 1\n"})
    assert m.propose(conf.id, verify=False).state == S.NEEDS_REVISION
    out = m.propose(doc.id, verify=False)
    assert (out.state, out.evidence) == (S.APPROVED, "untested") and ws.store.get(Validation, doc.id).no_code
    assert m.commit(doc.id).state == S.COMMITTED


def test_the_basis_of_a_real_run(ws):
    m = ws.manager
    ran, dark = start(ws, "a", STOCK), start(ws, "b", {"shop/hall.py": "def hall():\n    return 1\n"})
    for tx, evidence, missing in ((ran, "tested", []), (dark, "suite_only", ["shop/hall.py::hall"])):
        report = ws.verifier.verify_against(tx, m.trunk_head(), interactions=m.trace_targets(tx))
        got = m.rests_on(tx, report)
        assert (got.evidence, got.unexercised, got.has_code, got.lacks_tests) == (evidence, missing, True, bool(missing))
        assert m._evidence(tx.id, report) == (evidence, missing)
    assert m._own_code(ran, m._head_snapshot(ran)) == m.trace_targets(ran)


def test_the_old_names_still_answer():
    assert module._lacks_tests("untested", []) and module._lacks_tests("suite_only", ["x"]) and not module._lacks_tests("suite_only", [])
    assert not Basis("untested", has_code=False).lacks_tests and not changes_code([]) and changes_code(["a.md", "b.json"])


def test_how_a_conflict_was_cleared_and_first_seen(ws):
    m = ws.manager
    a, b = start(ws, "a", CENTS), start(ws, "b", USER)
    assert m.propose(a.id).state == S.APPROVED and m.commit(a.id).state == S.COMMITTED
    assert m.propose(b.id).state == S.NEEDS_REVISION
    bad = [c for c in m.conflicts(b.id) if c.status == C.VERIFIED_REGRESSION]
    assert bad and all(c.cleared == "" for c in bad)
    assert all(c.first_seen_by == ("run" if c.id.startswith("cf_run") else "analysis") for c in m.conflicts())
    m.rebase(b.id)  # the correction fits the new trunk only
    edit(b, {"shop/report.py": USER["shop/report.py"].replace("count(sku)}", "count(sku) // 100}")})
    assert m.propose(b.id).state == S.APPROVED
    done = [c for c in m.conflicts(b.id) if c.status == C.VERIFIED_COMPATIBLE]
    assert {c.cleared for c in done} <= {"exercised"} and all(c.cleared == "" for c in m.conflicts(b.id) if c.status not in (C.VERIFIED_COMPATIBLE, C.RESOLVED))


def test_cleared_without_being_run_and_opened_again(ws):
    m = ws.manager
    a = start(ws, "a", CENTS)
    b = start(ws, "b", {"shop/bulk.py": "from shop.stock import count\n\n\ndef bulk(sku):\n    return count(sku) >= 50\n"})
    m.propose(a.id), m.commit(a.id), m.propose(b.id)
    silent = [c for c in m.conflicts(b.id) if c.status == C.VERIFIED_COMPATIBLE and "main" in (c.tx_a, c.tx_b)]
    assert silent and {c.cleared for c in silent} == {"not_exercised"}
    m.observe(b.id)
    assert {c.cleared for c in m.conflicts(b.id) if c.id in {x.id for x in silent}} == {"not_exercised"}  # same content
    edit(b, {"shop/bulk.py": "from shop.stock import count\n\n\ndef bulk(sku):\n    return count(sku) > 50\n"})
    m.observe(b.id)
    again = [c for c in m.conflicts(b.id) if c.id in {x.id for x in silent} and c.status == C.SUSPECTED]
    assert again and all(c.cleared == "" for c in again)


def test_adopted_orders(ws):
    m = ws.manager
    a, b = start(ws, "a", STOCK), start(ws, "b", B)
    assert m.adopted_orders() == []
    m.adopt(SchedulePlan(tasks=[ScheduledTask(tx_id=a.id, wave=0, mode="optimistic"),
                                ScheduledTask(tx_id=b.id, wave=1, mode="optimistic", wait_for=[a.id])]))
    first, second = m.adopted_orders()
    assert (first.id, first.after, second.id, second.after) == (a.id, [], b.id, [a.id]) and first.adopted_at == second.adopted_at > 0
    [e] = [e for e in ws.store.events() if e.type == "schedule.adopted"]
    assert e.data["orders"] == {a.id: [], b.id: [a.id]}
    m.abort(a.id)
    assert [o.id for o in m.adopted_orders()] == [b.id]


def test_records_from_before_load():
    order = ScheduleOrder.model_validate_json('{"id": "tx_1", "after": ["tx_2"]}')
    old = json.loads(Conflict(tx_a="main", tx_b="t", kind="behavior").model_dump_json())
    del old["cleared"], old["first_seen_by"]
    c = Conflict.model_validate(old)
    assert order.adopted_at is None and (c.cleared, c.first_seen_by) == ("", "analysis")
    assert Validation.model_validate({"id": "t"}).no_code is False
