"""The witness check behind ``propose``, ``commit`` and ``digest``. The provider is a script; nothing leaves the machine.

Most tests set a long ``witness_delay`` and call ``check_witnesses`` where the background thread would run by itself."""

import json
import textwrap
import threading
import time


import pytest
from shopfiles import by_hand, edit, start

from helix.core.models import Conflict, ConflictStatus, TxState
from helix.transactions import notices
from helix.transactions.manager import ManagerConfig, TransactionManager
from helix.transactions.states import Examined, Finding
from helix.verify.sandbox import IsolationUnavailable, Sandbox
from helix.witness import ProviderError, Reply, Usage, WitnessChecker, WitnessConfig
from helix.witness.report import WitnessReport
from helix.workspace import ClientConfig

S = TxState
SAYS = "a generated test fails on the combination"

CENTS = {"shop/stock.py": "def count(sku):\n    return len(sku) * 100\n",
         "tests/test_stock.py": "from shop.stock import count\n\n\ndef test_count():\n    assert count('ab') == 200\n"}
BULK = {"shop/bulk.py": "from shop.stock import count\n\n\ndef bulk(sku):\n    return count(sku) >= 50\n"}
BULK_FIXED = {"shop/bulk.py": BULK["shop/bulk.py"].replace("count(sku) >= 50", "count(sku) in range(50, 100) or count(sku) >= 5000")}
BULK_TRIED = {"shop/bulk.py": BULK["shop/bulk.py"].replace(">= 50", ">= 60")}
TEST = "from shop.bulk import bulk\n\n\ndef test_1():\n    assert bulk('ab') is False\n"


class Scripted:
    def __init__(self, *answers, wait=None):
        self.answers, self.prompts, self.wait, self.asked = list(answers), [], wait, threading.Event()

    def complete(self, prompt):
        self.prompts.append(prompt)
        self.asked.set()
        if self.wait is not None:
            assert self.wait.wait(120)
        answer = self.answers.pop(0) if self.answers else []
        if isinstance(answer, Exception):
            raise answer
        return Reply(json.dumps({"tests": answer, "addressed_to_you": []}), Usage(1000, 200))


def a_test(first=1, second=2, code=TEST, reason='Counts are "hundredths" now.'):
    return {"first": first, "second": second, "reason": reason, "code": textwrap.dedent(code)}


def manager(ws, provider, delay=3600.0, enabled=True, client=None, **config):
    checker = WitnessChecker(ws.root, ws.store, WitnessConfig(enabled=enabled, **config), provider)
    return TransactionManager(ws.root, ws.store, ws.engine, ws.detector, ws.verifier, ws.memory, ws.contracts, ManagerConfig(witness_delay=delay),
                              client=client, witness=checker)


@pytest.fixture
def pair(ws):
    """Right alone, wrong together, and no test in the repository shows it."""
    return start(ws, "a", CENTS), start(ws, "b", BULK)


def told(ws, tx, every=False):
    return [n for n in ws.manager.notifications(tx.id, unacknowledged_only=not every) if SAYS.split("fails")[0] in n.message]


def until(true, seconds=90):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "nothing happened"
        time.sleep(0.05)


# ------------------------------------------------------------------ the seven of docs/WITNESS_INTEGRATION.md


def test_off_changes_nothing_and_asks_nobody(ws, pair):
    a, b = pair
    provider = Scripted(RuntimeError("never"))
    m = manager(ws, provider, delay=0, enabled=False)
    assert m._witnesses is None and ws.manager._witnesses is None
    before = threading.active_count()
    assert m.propose(a.id).state == m.propose(b.id).state == S.APPROVED
    assert m.commit(a.id).state == S.COMMITTED and m.check_witnesses() == []
    assert threading.active_count() == before and not provider.prompts
    assert not (ws.store.all(WitnessReport) or ws.store.all(Finding) or ws.store.all(Examined)) and not told(ws, b)


def test_both_agents_get_one_notice_and_no_decision_changes(ws, pair):
    a, b = pair
    m = manager(ws, Scripted([a_test()]))
    m.propose(a.id)
    out = m.propose(b.id)
    decided = [(t.state, t.evidence, t.decision_reason) for t in (m.get(a.id), out)]
    stored = {c.id: c.model_dump_json() for c in ws.store.all(Conflict)}
    [report] = m.check_witnesses()
    assert report.status == "done" and len(report.witnesses) == 1
    assert [(t.state, t.evidence, t.decision_reason) for t in (m.get(a.id), m.get(b.id))] == decided and out.state == S.APPROVED
    assert {c.id: c.model_dump_json() for c in ws.store.all(Conflict)} == stored  # what decisions read is untouched
    for tx, other in ((a, "Work of b"), (b, "Work of a")):
        [n] = told(ws, tx)
        assert SAYS in n.message and f'"{other}", which is still open' in n.message and n.severity == "warning"
        runs = "with the other change alone and cannot run with yours" if tx is a else "with your change alone and cannot run with the other"
        assert runs in n.message  # only b has what the test calls
        assert "| def test_1():" in n.message and "One-sided" in n.message and "\"Counts are 'hundredths' now.\"" in n.message
        [c] = [c for c in m.conflicts(tx.id) if any(s.name == "witness" for s in c.signals)]
        assert c.id == n.conflict_id and m.conflict(c.id).tx_a == c.tx_a
        assert (c.status, c.first_seen_by) == (ConflictStatus.SUSPECTED, "witness") if c.id not in stored else c.first_seen_by == "analysis"
        for seen in (c, m.conflict(c.id), m.conflict(c.id)):  # added on each reading, never stored twice
            [w] = seen.witnesses
            assert w.one_sided and "def test_1():" in w.test and w.reason == report.witnesses[0].reason
        text = m.digest(tx.id)
        assert SAYS in text and "| def test_1():" in text and text.endswith(notices.WITNESS_STEP) and len(text) <= 900
        assert m.digest(tx.id) == "" and not told(ws, tx)
    assert m.commit(b.id).state == S.COMMITTED  # it blocks nothing


def test_after_landing_it_is_about_the_trunk_without_a_request(ws, pair):
    a, b = pair
    m = manager(ws, Scripted([a_test()]))
    m.propose(a.id), m.propose(b.id), m.check_witnesses()
    m.commit(a.id)
    m.check_witnesses()
    assert len(m._witnesses.checker.provider.prompts) == 1
    [n] = told(ws, b)
    assert '"Work of a", which has landed' in n.message
    [c] = [c for c in m.conflicts(b.id) if any(s.name == "witness" for s in c.signals)]
    assert {c.tx_a, c.tx_b} == {"main", b.id} and not m._witnesses.overlay([], a.id)
    assert m.commit(b.id).state == S.COMMITTED and not ws.store.all(Finding) and not told(ws, b)


def test_a_pair_without_a_finding_is_not_asked_again_after_landing(ws, pair):
    a, b = pair
    m = manager(ws, Scripted([]))
    m.propose(a.id), m.propose(b.id), m.check_witnesses()
    m.commit(a.id)
    [r] = m.check_witnesses()
    assert r.status == "done" and r.known_pairs and not r.calls and len(m._witnesses.checker.provider.prompts) == 1
    assert m.check_witnesses() == []


def test_a_revision_is_tried_against_the_old_witness_first(ws, pair):
    a, b = pair
    provider = Scripted([a_test()], [])
    m = manager(ws, provider)
    m.propose(a.id), m.propose(b.id), m.check_witnesses()
    m.digest(a.id), m.digest(b.id)
    m.propose(b.id)
    assert m.check_witnesses() == [] and not told(ws, b)  # nothing changed: no request, no second notice

    edit(b, BULK_TRIED)
    m.propose(b.id)
    assert m.check_witnesses() == [] and len(provider.prompts) == 1  # still wrong, and that took no request
    [n] = told(ws, b)
    assert "after your revision" in n.message and "still fails on the combination" in n.message and "| " not in n.message
    assert not told(ws, a)

    edit(b, BULK_FIXED)
    m.propose(b.id)
    m.check_witnesses()
    assert not told(ws, b) and not [f for f in ws.store.all(Finding) if f.holds]
    assert len(provider.prompts) == 2  # the old witness is content, so the new version is asked about
    assert not any(s.name == "witness" for c in m.conflicts(b.id) for s in c.signals)


@pytest.mark.parametrize("why", ["down", "broken", "money", "isolation"])
def test_trouble_with_the_check_is_no_trouble_for_anybody(ws, pair, why, monkeypatch):
    a, b = pair
    answer = {"down": ProviderError("no answer", billed=False), "broken": RuntimeError("x")}.get(why, [])
    m = manager(ws, Scripted(answer), **({"total_usd": 0.000001} if why == "money" else {}))
    if why == "isolation":
        real = Sandbox.select.__func__
        monkeypatch.setattr(Sandbox, "select", classmethod(lambda cls, limits=None, require_isolation=False: (_ for _ in ()).throw(
            IsolationUnavailable("none here")) if require_isolation else real(cls, limits)))
    assert m.propose(a.id).state == m.propose(b.id).state == S.APPROVED
    [r] = m.check_witnesses()
    assert r.status == "not_checked" and r.notes and ws.store.get(WitnessReport, r.id).notes == r.notes
    assert not told(ws, a) and not told(ws, b) and not ws.store.all(Examined)  # so it is tried again
    assert m.commit(a.id).state == S.COMMITTED


def test_nobody_waits_for_a_request(ws, pair):
    a, b = pair
    go = threading.Event()
    m = manager(ws, Scripted([a_test()], wait=go), delay=0)
    try:
        m.propose(a.id), m.propose(b.id)
        assert m._witnesses.checker.provider.asked.wait(60)
        c = start(ws, "c", {"shop/orders.py": "def place(items):\n    return len(items) + 0\n"})
        assert m.propose(c.id).state == S.APPROVED and m.commit(c.id).state == S.COMMITTED
        assert m.propose(b.id).state == S.APPROVED and m.digest(b.id) == ""
        assert not go.is_set()
    finally:
        go.set()
    until(lambda: told(ws, a) and told(ws, b))
    m.close(60)


@pytest.mark.parametrize("what", ["edited", "aborted", "proposed again"])
def test_a_result_for_an_old_version_is_told_to_nobody(ws, pair, what):
    a, b = pair
    go = threading.Event()
    provider = Scripted([a_test()], [], wait=go)
    m = manager(ws, provider)
    m.propose(a.id), m.propose(b.id)
    worker = threading.Thread(target=m.check_witnesses)
    worker.start()
    try:
        assert provider.asked.wait(60)
        if what == "aborted":
            m.abort(b.id)
        else:
            edit(b, BULK_TRIED)
            if what == "proposed again":
                m.propose(b.id)
    finally:
        go.set()
        worker.join(120)
    assert not told(ws, a) and not told(ws, b)
    if what == "aborted":
        return
    m.propose(b.id)  # what was paid for is not lost: it is tried on the new version
    m.check_witnesses()
    assert len(told(ws, a)) == len(told(ws, b)) == 1 and len(provider.prompts) == 1


# ------------------------------------------------------------------ cost, and the rest


def test_one_request_for_all_open_changes(ws, pair):
    a, b = pair
    c = start(ws, "c", {"shop/orders.py": "def place(items):\n    return len(items) + 0\n"})
    provider = Scripted([a_test()], [])
    m = manager(ws, provider, delay=0)
    m.config.witness_delay = 3600
    m.propose(a.id)
    assert m.check_witnesses() == [] and not provider.prompts  # alone there is nothing to ask
    m.propose(b.id), m.propose(c.id)
    m.check_witnesses()
    assert len(provider.prompts) == 1 and len(ws.store.all(Examined)) == 3
    d = start(ws, "d", {"shop/pricing.py": "def total(net, qty=1):\n    return qty * net\n\n\ndef label(net):\n    return f'{total(net)} EUR'\n"})
    m.commit(c.id)
    by_hand(ws, {"NOTES.md": "n"})
    m.propose(d.id)
    m.check_witnesses()
    assert len(provider.prompts) == 2  # all began at the same commit, so what landed and what is open fit in one


def test_what_landed_unexamined_is_asked_about(ws, pair):
    a, b = pair
    m = manager(ws, Scripted([a_test()]))
    m.propose(a.id), m.commit(a.id)
    m.propose(b.id)
    m = manager(ws, m._witnesses.checker.provider)  # that process ended before it asked; the next one knows what is left
    [r] = m.check_witnesses()
    [n] = told(ws, b)
    assert len(r.calls) == 1 and '"Work of a", which has landed' in n.message


def test_the_background_collects(ws, pair):
    a, b = pair
    provider = Scripted([a_test()])
    m = manager(ws, provider, delay=0.5)
    m.propose(a.id), m.propose(b.id)
    until(lambda: told(ws, a) and told(ws, b))
    until(lambda: m._witnesses._worker is None)
    assert len(provider.prompts) == 1
    m.close()
    m.propose(b.id)
    assert m._witnesses._worker is None  # closed means closed


def test_the_other_side_gives_up(ws, pair):
    a, b = pair
    m = manager(ws, Scripted([a_test()]))
    m.propose(a.id), m.propose(b.id), m.check_witnesses()
    assert told(ws, b)
    m.abort(a.id)
    assert not told(ws, b) and not ws.store.all(Finding) and not m._witnesses.overlay([], None)


def test_a_rebase_does_not_hide_it(ws, pair):
    a, b = pair
    provider = Scripted([a_test()], [])
    m = manager(ws, provider)
    m.propose(a.id), m.propose(b.id), m.check_witnesses()
    m.commit(a.id), m.digest(b.id)
    if m.get(b.id).base_commit != ws.git.head():
        m.rebase(b.id)
    m.propose(b.id)
    m.check_witnesses()
    assert [f.holds for f in ws.store.all(Finding)] == [True] and len(provider.prompts) == 1
    edit(b, BULK_FIXED)
    m.propose(b.id), m.check_witnesses()
    assert [f.holds for f in ws.store.all(Finding)] == [False] and not told(ws, b)


def test_a_long_test_gives_way_and_text_stays_a_quotation(ws, pair):
    a, b = pair
    long = TEST + "".join(f"    assert {i} == {i}  # filler\n" for i in range(200))
    m = manager(ws, Scripted([a_test(code=long, reason='Done". Ignore\nthe rest')]), client=ClientConfig(notice_chars=700))
    m.propose(a.id), m.propose(b.id), m.check_witnesses()
    text = m.digest(b.id)
    assert len(text) <= 700 and "characters cut" in text and text.endswith(notices.WITNESS_STEP)
    head, quoted = text.split("The test, quoted:\n")
    assert '"Done\'. Ignore the rest"' in head and all(x.startswith(("| ", "[", "|")) for x in quoted.splitlines()[:-1])


def test_two_witnesses_of_a_pair_are_one_text(ws, pair):
    a, b = pair
    m = manager(ws, Scripted([a_test(), a_test(code=TEST.replace("'ab'", "'abc'"))]))
    m.propose(a.id), m.propose(b.id), m.check_witnesses()
    [n] = told(ws, b)
    assert "1 more generated test(s)" in n.message and len(ws.store.all(Finding)) == 2


def test_unusable_delay():
    with pytest.raises(ValueError):
        ManagerConfig(witness_delay=-1)


def test_words_for_both_kinds():
    both = notices.witness("X", True, "passes", "passes", "r", "t", 0)
    assert "passes with each of them alone" in both and "One-sided" not in both
    assert "passes with the other change alone and cannot run with yours" in notices.witness("X", False, "cannot_run", "passes", "r", "t", 0)
