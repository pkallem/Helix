"""What a rebase means for open conflicts, the short texts for an agent, and the cause of a rejection."""

import subprocess
from pathlib import Path

import pytest
from shopfiles import A, B, B_FIXED, STOCK, by_hand, edit, on, start, unread

from helix.core.models import Conflict, ConflictKind, ConflictStatus, TxState
from helix.transactions import carry, notices
from helix.transactions.manager import TransactionManager
from helix.workspace import ClientConfig, Workspace

S, C = TxState, ConflictStatus


def land(ws, tx, verify=False):
    out = ws.manager.propose(tx.id, verify=verify)
    assert out.state == S.APPROVED, out.decision_reason
    assert ws.manager.commit(tx.id).state == S.COMMITTED


def client(ws, **kw):
    m = ws.manager
    return TransactionManager(ws.root, ws.store, ws.engine, ws.detector, ws.verifier, ws.memory, ws.contracts, m.config,
                              client=ClientConfig(**kw))


CENTS = {"shop/stock.py": "def count(sku):\n    return len(sku) * 100\n",
         "tests/test_stock.py": "from shop.stock import count\n\n\ndef test_count():\n    assert count('ab') == 200\n"}
USER = {"shop/report.py": "from shop.stock import count\n\n\ndef report(sku):\n    return f'{count(sku)} pieces'\n",
        "tests/test_report.py": "from shop.report import report\n\n\ndef test_report():\n    assert report('ab') == '2 pieces'\n"}


def test_a_rebase_settles_no_reproduced_conflict(ws):
    """Same interface, other meaning: only running both shows it, and after a rebase the analysis has nothing to compare."""
    m = ws.manager
    a, b = start(ws, "a", CENTS), start(ws, "b", USER)
    m.observe(b.id)
    land(ws, a, verify=True)
    m.propose(b.id)

    def open_():
        return {c.id: c.status for c in m.conflicts(b.id) if "main" in (c.tx_a, c.tx_b) and c.status not in (C.RESOLVED, C.VERIFIED_COMPATIBLE)}

    before = open_()
    assert C.VERIFIED_REGRESSION in before.values()
    [note] = [n for n in unread(ws, b) if before.get(n.conflict_id) == C.VERIFIED_REGRESSION]
    m.rebase(b.id)
    assert open_() == before and note.id in [n.id for n in unread(ws, b)]
    m.acknowledge(note.id)
    m.observe(b.id)
    by_hand(ws, {"NOTES.md": "n"})  # the trunk goes on, and another rebase changes nothing either
    m.rebase(b.id)
    assert open_() == before
    out = m.propose(b.id)
    assert out.state == S.NEEDS_REVISION and C.VERIFIED_REGRESSION in open_().values()
    assert not [n for n in unread(ws, b) if n.conflict_id == note.conflict_id]  # said once
    edit(b, {"shop/report.py": USER["shop/report.py"].replace("count(sku)}", "count(sku) // 100}")})
    assert m.propose(b.id).state == S.APPROVED and open_() == {}
    assert m.commit(b.id).state == S.COMMITTED


def test_a_passing_run_ends_it_without_an_edit(ws):
    """The trunk took the change back, so after another rebase nothing is wrong any more."""
    m = ws.manager
    a, b = start(ws, "a", CENTS), start(ws, "b", USER)
    land(ws, a, verify=True)
    m.propose(b.id)
    m.rebase(b.id)
    ws.git.run("revert", "--no-edit", "HEAD")
    m.rebase(b.id)
    assert C.VERIFIED_REGRESSION in {c.status for c in m.conflicts(b.id)}
    assert m.propose(b.id).state == S.APPROVED
    assert not {c.status for c in m.conflicts(b.id)} & {C.VERIFIED_REGRESSION, C.DETECTED}


def test_one_line_per_open_change_once(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    m.observe(a.id)
    text = m.digest(b.id)
    assert "\n" not in text and '"Work of a"' in text and "`shop/pricing.py::total`" in text and "Go on with your task" in text
    assert m.digest(b.id) == "" and m.digest(a.id) == ""
    edit(a, {**A, "shop/pricing.py": A["shop/pricing.py"] + "\n\ndef more(x):\n    return x\n"})
    m.observe(a.id)
    assert m.digest(b.id) == ""


def test_what_landed_is_rebased_first_and_explained_once(ws):
    m = ws.manager
    a, b = start(ws, "a", A), start(ws, "b", B)
    land(ws, a)
    assert unread(ws, b)
    text = m.digest(b.id)
    assert text.startswith('"Work of a" has landed and is now in your worktree (it changed shop/pricing.py')
    assert "+def total(net, qty, currency):" in text and "currency" in text.splitlines()[-1] and "ebase" not in text and len(text) <= 900
    assert "currency" in (Path(b.worktree) / "shop/pricing.py").read_text()
    assert (Path(b.worktree) / "shop/orders.py").read_text() == B["shop/orders.py"] and not unread(ws, b)
    assert m.digest(b.id) == ""
    edit(b, B_FIXED)  # settled, and then opened again
    m.observe(b.id)
    edit(b, B)
    m.observe(b.id)
    assert m.digest(b.id) == ""
    edit(b, B_FIXED)
    land(ws, b)


def test_one_text_per_landed_transaction_and_a_limit(ws):
    m = ws.manager
    a, c = start(ws, "a", A), start(ws, "c", {"shop/stock.py": "def count(sku, place):\n    return len(sku)\n",
                                              "tests/test_stock.py": "from shop.stock import count\n\n\ndef test_count():\n    assert count('ab', 1) == 2\n"})
    b = start(ws, "b", {**B, "shop/x.py": "from shop.stock import count\n\n\ndef x():\n    return count('a')\n"})
    land(ws, a)
    land(ws, c)
    texts = m.digest(b.id).split("\n\n")
    assert sorted(t.split(" has landed")[0] for t in texts) == ['"Work of a"', '"Work of c"'] and not unread(ws, b)
    d = start(ws, "d", B)
    by_hand(ws, {"shop/pricing.py": A["shop/pricing.py"].replace("currency", "money")})
    m.observe(d.id)
    short = client(ws, notice_chars=200)
    assert all(len(t) <= 200 for t in short.digest(d.id).split("\n\n"))


def test_the_code_gives_way_before_the_step():
    c = Conflict(tx_a="main", tx_b="t", kind=ConflictKind.BEHAVIOR, risk=1, symbols=["m.py::f"], explanation="It changed.",
                 suggested_action="Adapt your call.")
    subject = notices.Subject("m.py::f", old_source="", new_source="\n".join(f"line_{i} = {i}" * 3 for i in range(14)))
    for limit in (120, 250, 400, 900):
        text = notices.landed("T has landed.", [(c, subject, True)], limit)
        assert len(text) <= limit and text.endswith("Adapt your call."), text
    assert "line_9" in text and "characters cut" in notices.landed("T has landed.", [(c, subject, True)], 400)


@pytest.mark.parametrize("trouble", ["merge in progress", "edited all the time", "file in the way"])
def test_a_refused_rebase_is_said_and_loses_nothing(ws, monkeypatch, trouble):
    m = ws.manager
    a, b = start(ws, "a", {**A, "shop/new.cfg": "theirs\n"}), start(ws, "b", B)
    w, n = Path(b.worktree), []
    if trouble == "file in the way":
        (ws.root / ".git/info/exclude").open("a").write("*.cfg\n")
        (w / "shop/new.cfg").write_text("mine\n")
        subprocess.run(["git", "add", "-f", "shop/new.cfg"], cwd=a.worktree, check=True)
    land(ws, a)
    notes = [x.id for x in unread(ws, b)]
    if trouble == "merge in progress":
        ws.git.run("commit", "-qam", "x", "--allow-empty", cwd=w)
        gitdir = Path(ws.git.run("rev-parse", "--absolute-git-dir", cwd=w).strip())
        (gitdir / "rebase-merge").mkdir()
    elif trouble == "edited all the time":
        monkeypatch.setattr(carry, "_at", lambda step: step == "checked" and (n.append(1), edit(b, {"shop/pricing.py": f"X = {len(n)}\n"})))
    text = m.digest(b.id)
    assert "not in your worktree yet, because that was refused: " in text and len(text) <= 900, text
    assert notes and set(notes) <= {x.id for x in unread(ws, b)}
    assert m.get(b.id).base_commit == b.base_commit
    if trouble == "merge in progress":
        assert m.digest(b.id) == ""  # said once
        (gitdir / "rebase-merge").rmdir()
    elif trouble == "file in the way":
        assert (w / "shop/new.cfg").read_text() == "mine\n"
        (w / "shop/new.cfg").unlink()
    else:
        assert (w / "shop/pricing.py").read_text() == f"X = {len(n)}\n"
        monkeypatch.undo()
        ws.git.run("checkout", b.base_commit, "--", "shop/pricing.py", cwd=w)
    assert "is now in your worktree" in m.digest(b.id) and not set(notes) & {x.id for x in unread(ws, b)}
    assert (w / "shop/orders.py").read_text() == B["shop/orders.py"]


def test_the_settings_of_the_client(ws):
    a, b = start(ws, "a", A), start(ws, "b", B)
    ws.manager.observe(a.id)
    assert client(ws, early_line=False).digest(b.id) == ""
    land(ws, a)
    for m, kw in ((client(ws, sync_on_notice=False), {}), (ws.manager, {"sync": False})):
        assert m.digest(b.id, **kw) in ("", "A change that concerns you has landed. It is not in your worktree yet.")
        assert unread(ws, b) and ws.manager.get(b.id).base_commit == b.base_commit
    assert "is now in your worktree" in client(ws, style="lean").digest(b.id)


def test_a_digest_does_not_undo_an_approval(ws):
    a, b = start(ws, "a", STOCK), start(ws, "b", {"shop/x.py": "from shop.stock import count\n\n\ndef x():\n    return count('a')\n"})
    assert ws.manager.propose(b.id, verify=False).state == S.APPROVED
    land(ws, a)
    assert ws.manager.digest(b.id) == "" and ws.manager.get(b.id).state == S.APPROVED
    assert ws.manager.commit(b.id).state == S.COMMITTED and "shop/x.py" in on(ws)


def test_a_rejection_names_the_peer_it_comes_from(ws, monkeypatch):
    m = ws.manager
    a, b = start(ws, "a", CENTS), start(ws, "b", USER)
    assert m.propose(a.id).state == S.APPROVED
    real = ws.verifier.verify_pair
    monkeypatch.setattr(ws.verifier, "verify_pair", lambda *x, **k: real(*x, **k).model_copy(update={"blamed_tx": b.id}))
    out = m.propose(b.id)
    assert out.state == S.NEEDS_REVISION and m.waiting_for(b.id) == [a.id], out.decision_reason
    assert m.commit(a.id).state == S.COMMITTED and m.waiting_for(b.id) == []
    monkeypatch.undo()
    with Workspace(ws.root) as other:
        assert other.manager.waiting_for(b.id) == [] and other.manager.propose(b.id).state == S.NEEDS_REVISION
