"""Study W4 without a model and without a sealed case: streams, arm 2 and scoring."""

import json
import subprocess
import sys

import pytest

from helix.bench import witness_unseen as w4
from helix.bench.budget import Ledger
from helix.witness import Prompt, ProviderError
from helix.witness.material import SYSTEM


def test_streams_hold_every_case_once_and_keep_twins_and_textual_conflicts_apart():
    # case k is (A, B); cases 0 and 1 share B, the changes of cases 2 and 3 cannot be merged with each other
    pairs = [(0, 1), (1, 2), (3, 4), (5, 6), (7, 8), (9, 10), (11, 12)]
    last, textual, spare = [1, 1, 4, 6, 8, 10, 12], {frozenset((4, 5)), frozenset((0, 20))}, list(range(20, 36))
    got = w4.build_streams("r", pairs, last, textual, spare)
    assert got == w4.build_streams("r", pairs, last, textual, spare)
    where = [[n for n, s in enumerate(got) if set(p) <= set(s)] for p in pairs]
    assert all(len(x) == 1 for x in where) and where[0] != where[1] and where[2] != where[3]
    for s in got:
        assert len(s) == len(set(s)) == 16 and sum(i < 20 for i in s) <= w4.REAL
        assert not any(t <= set(s) for t in textual)


def test_a_fifth_case_starts_a_new_stream():
    got = w4.build_streams("r", [(2 * k, 2 * k + 1) for k in range(5)], [2 * k + 1 for k in range(5)], set(), list(range(20, 36)))
    assert sorted(sum(i < 20 for i in s) for s in got) == [2, 8]


def test_arm_2_gets_the_words_of_the_product_except_for_the_tests():
    start, end = SYSTEM.split("Go through the pairs of changes.")[0], SYSTEM[SYSTEM.index("Everything between the tags"):]
    assert w4.ASK.startswith(start) and w4.ASK.endswith(end) and "sandbox" not in w4.ASK and "test_1" not in w4.ASK
    with pytest.raises(ValueError):
        w4._between("another prompt", "Go through", "Everything", "")


def ask(tmp_path, *answers):
    rec = w4.Recorder(w4.Scripted(*answers), Ledger(tmp_path / "ledger.json", 1.0), "t")
    return w4.arm_asked([7, 3, 5], Prompt("s", "same", "text", {}, 100), rec), rec


def test_arm_2_numbers_become_changes_and_nonsense_is_left_out(tmp_path):
    say = {"conflicts": [{"first": 1, "second": 2}, {"first": 3, "second": 3}, {"first": 0, "second": 1}, {"first": 2, "second": 9}]}
    got, rec = ask(tmp_path, ProviderError("lost", retry=True), json.dumps(say))
    assert got["flagged"] == [[3, 7]] and got["status"] == "done"
    assert rec.state == "answered" and [("unanswered" in c) for c in rec.calls] == [True, False]
    assert rec.prompts[0].stable == "same" and rec.prompts[0].text == "text" and rec.prompts[0].system == w4.ASK


def test_arm_2_without_an_answer_or_with_a_bad_one(tmp_path):
    got, rec = ask(tmp_path, ProviderError("lost", retry=True))
    assert got["status"] == "not_checked" and rec.state == "unanswered" and len(rec.calls) == 2
    got, rec = ask(tmp_path, "no json")
    assert got["status"] == "not_checked" and rec.state == "answered"


def test_the_ledger_can_refuse(tmp_path):
    rec = w4.Recorder(w4.Scripted("{}"), Ledger(tmp_path / "ledger.json", 0.0), "t")
    assert w4.arm_asked([1, 2], Prompt("s", "", "t", {}, 100), rec)["flagged"] == [] and rec.state == "refused"


ROW = {"split": "x", "repo": "r", "changes": [[f"c/{i}", "real" if i < 5 else "generated"] for i in range(6)], "streams": [[0, 1, 2, 5], [0, 1, 3, 4]],
       "cases": [{"id": "one", "label": "conflict", "pair": [0, 1]}, {"id": "two", "label": "joint", "pair": [3, 4]}, {"id": "three", "label": "conflict", "pair": [0, 2]}],
       "truth": [{"pair": [0, 1], "existing": [], "sides": ["t"], "hidden": []}, {"pair": [3, 4], "existing": [], "sides": [], "hidden": ["h"]},
                 {"pair": [0, 2], "existing": [], "sides": [], "hidden": ["h"]}, {"pair": [1, 2], "existing": ["e"], "sides": [], "hidden": []}],
       "detector": {"found": [[0, 1, 0.9], [2, 5, 0.2]], "announced_from": 0.45}}  # fmt: skip


def answer(stream, arm, flagged, unguarded=None, named=None):
    more = {"unguarded": flagged if unguarded is None else unguarded, "named": named or flagged, "guards": []} if arm == "witness" else {}
    return {"repo": "r", "stream": stream, "arm": arm, "state": "answered", "flagged": flagged, "requests": [{"usd": 0.001}], **more}


ANSWERS = [answer(0, "witness", [[0, 1], [0, 2]], [[0, 1]], [[0, 1], [0, 2], [1, 5]]), answer(1, "witness", [[3, 4]]),
           answer(0, "asked", [[0, 2], [2, 5]]), answer(1, "asked", [[0, 1], [0, 3], [2, 5]])]  # fmt: skip


def test_scoring_counts_a_pair_once():
    got = w4.judge(ROW, ANSWERS)
    assert got["conflicts"] == {(0, 1), (0, 2), (1, 2)} and got["joint"] == {(3, 4)} and got["labelled"] == {(0, 1), (0, 2)}
    arms = got["arms"]
    assert arms[w4.MAIN]["found"] == {(0, 1)} and arms[w4.SEEN]["found"] == {(0, 1), (0, 2)}
    assert arms[w4.SEEN]["false"] == set() and arms[w4.SEEN]["joint"] == {(3, 4)}
    assert arms[w4.NAMED]["false"] == {(1, 5)}
    # (0, 1) was named in the second stream only: not found, and no false alarm either
    assert arms[w4.ASKED]["found"] == {(0, 2)} and arms[w4.ASKED]["false"] == {(2, 5), (0, 3)}
    assert arms[w4.DETECTOR]["false"] == {(2, 5)} and arms[w4.LOUD]["false"] == set()
    assert arms[w4.QUEUE]["found"] == {(1, 2)} and arms[w4.FULL]["found"] == {(0, 1), (1, 2)}
    assert got["pairs"] == 6 + 6 - 1 and got["changes"] == 8 and got["real"] == 5


def counts(n, main, false, other=0, other_false=0):
    """One repository with ``n`` conflicts, of which the check without guards finds ``main``."""
    pairs = [(0, k + 1) for k in range(n)]
    wrong = lambda k: {(100, 101 + x) for x in range(k)}  # noqa: E731
    arms = {a: {"found": set(), "false": set(), "joint": set()} for a in w4.ARMS}
    arms[w4.MAIN]["found"], arms[w4.SEEN]["found"], arms[w4.SEEN]["false"] = set(pairs[:main]), set(pairs), wrong(false)
    arms[w4.ASKED]["found"], arms[w4.ASKED]["false"] = set(pairs[:other]), wrong(other_false)
    return {"repo": "r", "conflicts": set(pairs), "labelled": set(pairs), "joint": set(), "changes": 1600, "real": 8, "pairs": 120, "arms": arms}


@pytest.mark.parametrize(("n", "found", "false", "result", "claim"), [
    (13, 8, 1, "met", False), (13, 7, 0, "not met", False),  # 0.615 and 0.538
    (15, 9, 0, "met", False), (15, 8, 0, "not met", False), (5, 3, 0, "met", False),  # exactly 0.60
    (13, 8, 2, "not met", False),  # 1,600 changes do not allow a second false alarm
    (13, 11, 1, "met", False), (13, 12, 1, "met", True), (13, 13, 0, "met", True),  # lower limits 0.55, 0.64, 0.75
    (13, 13, 2, "not met", False)])  # fmt: skip
def test_the_mark_at_its_borders(n, found, false, result, claim):
    got = w4.verdict(w4.summary([counts(n, found, false)]))
    assert got["result"] == result and got["may claim at least 60% on unseen code"] is claim
    low, high = got["exact interval of the recall"]
    assert low < found / n <= high and (low > 0.60) == (found >= 12)


@pytest.mark.parametrize(("n", "main", "other", "false", "other_false", "shown"), [
    (20, 14, 16, 0, 1, True), (20, 14, 17, 0, 1, False),  # exactly 0.10 less, and 0.15
    (30, 20, 23, 1, 2, True), (13, 9, 10, 0, 1, True), (13, 8, 10, 0, 1, False),  # 0.077 and 0.154
    (20, 18, 16, 1, 1, False), (20, 18, 16, 0, 0, False), (20, 18, 16, 2, 1, False)])  # fmt: skip
def test_the_comparison_at_its_borders(n, main, other, false, other_false, shown):
    got = w4.compare([counts(n, main, false, other, other_false)])
    assert got["result"] == ("benefit shown" if shown else "no benefit shown (undecided)")


def test_no_conflicts_no_statement():
    assert "nothing can be said" in w4.verdict(w4.summary([counts(0, 0, 0)]))["result"] and "nothing" in w4.compare([counts(0, 0, 0)])["result"]


def write(folder, split, answers):
    (folder / f"w4-streams-{split}.jsonl").write_text(json.dumps(ROW) + "\n")
    (folder / f"w4-{split}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in answers))


def test_the_report(tmp_path, capsys):
    write(tmp_path, "blind", ANSWERS)
    write(tmp_path, "heldout", ANSWERS)
    got = w4.report(["blind", "heldout"], tmp_path)
    blind, heldout = got["splits"]
    assert blind["mark"]["result"] == "not met" and heldout["mark"]["result"].startswith("no mark: held-out")
    both = got["against arm 2"]
    assert both["conflicts"] == 6 and both["found"] == [2, 2] and both["false alarms"] == [0, 4] and both["result"] == "benefit shown"
    said = capsys.readouterr().out
    assert said.count(w4.QUEUE) == said.count(w4.FULL) == 2 and "exact interval" in said and "exact 0.01 to 0.91" in said


def test_an_incomplete_split_gets_no_mark_and_no_comparison(tmp_path):
    write(tmp_path, "blind", ANSWERS[:3])
    write(tmp_path, "heldout", ANSWERS)
    got = w4.report(["blind", "heldout"], tmp_path)
    assert got["splits"][0]["mark"] == {"result": "no mark: incomplete"} and got["splits"][0]["missing"] == [["r", 1, "asked"]]
    assert got["against arm 2"]["result"].startswith("not judged")
    unanswered = [*ANSWERS[:3], {**ANSWERS[3], "state": "unanswered"}]
    write(tmp_path, "blind", unanswered)
    assert w4.report(["blind"], tmp_path)["splits"][0]["mark"] == {"result": "no mark: incomplete"}
    write(tmp_path, "blind", ANSWERS)
    assert w4.report(["blind"], tmp_path)["against arm 2"]["result"].startswith("not judged")
    (tmp_path / "w4-streams-blind.jsonl").write_text("")
    assert w4.report(["blind"], tmp_path)["splits"][0]["mark"] == {"result": "no mark: incomplete"}


def test_incomplete_without_the_repositories_set_apart_gets_no_mark_either(tmp_path, monkeypatch):
    monkeypatch.setitem(w4.APART, "blind", lambda: {"r"})
    write(tmp_path, "blind", ANSWERS[:3])
    assert w4.report(["blind"], tmp_path)["splits"][0]["without"]["mark"] == {"result": "no mark: incomplete"}


def test_the_split_is_scored_again_without_the_repositories_set_apart(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(w4.APART, "blind", lambda: {"s", "not here"})
    (tmp_path / "w4-streams-blind.jsonl").write_text("".join(json.dumps({**ROW, "repo": x}) + "\n" for x in "rs"))
    (tmp_path / "w4-blind.jsonl").write_text("".join(json.dumps({**a, "repo": x}) + "\n" for a in ANSWERS for x in "rs"))
    got = w4.report(["blind"], tmp_path)["splits"][0]
    assert got["all"]["repositories"] == 2 and got["all"]["conflicts"] == 6
    assert got["without"]["left_out"] == ["s"] and got["without"]["repositories"] == 1 and got["without"]["conflicts"] == 3
    assert "without s:" in capsys.readouterr().out


def test_the_cap():
    assert w4.CAP == 0.35 and w4.STOP == 3.60


@pytest.mark.parametrize("args", [["freeze"], ["prepare"], ["prepare", "--split", "heldout"], ["freeze", "--open-sealed", "--split", "dev"]])
def test_sealed_cases_need_the_switch_and_the_paid_run_needs_sealed_cases(args):
    p = subprocess.run([sys.executable, "-m", "helix.bench.witness_unseen", *args], capture_output=True, text=True)
    assert p.returncode == 2 and ("--open-sealed" in p.stderr or "sealed cases only" in p.stderr)


def test_title_adds_no_words():
    assert w4.title("Add x. Then more.") == "Add x."
    long = "word " * 40
    assert len(w4.title(long)) <= 70 and long.startswith(w4.title(long))
