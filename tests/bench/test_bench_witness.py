"""The studies on the need for the detector, without model calls."""

from types import SimpleNamespace

import pytest

from helix.bench import cases, intent, stats, witness


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(witness, "OUT", tmp_path)
    for name in ("STREAMS", "W1", "W2", "TRUTH", "CHECKED"):
        monkeypatch.setattr(witness, name, tmp_path / f"{name}.jsonl")
    return tmp_path


def repository(diffs):
    r = object.__new__(witness.Repository)
    r.diff = lambda i: diffs[i]
    return r


def test_prompts_without_a_pair_do_not_speak_of_a_suspicion():
    for text in (witness.JUDGE_0, witness.WRITER_0, witness.ALL_PATCHES, witness.PER_LANDING):
        assert "suspect" not in text and "static" not in text


def test_a_changed_pilot_prompt_is_noticed():
    with pytest.raises(ValueError):
        witness._swap("a b a", ("a", "c"))


def test_the_material_without_a_pair_ends_before_the_suspicion():
    m = SimpleNamespace(repo=None, shas={}, both="<merged_program>x</merged_program>\n<suspicion>\nsecret\n</suspicion>")
    assert witness.Unnamed(m).both == "<merged_program>x</merged_program>"


def test_the_filter_of_shared_names():
    header = "--- a/{0}\n+++ b/{0}\n@@ -1 +1 @@ def {1}\n"
    r = repository({0: (header.format("a.py", "price()") + "+    return total\n", {"a.py"}), 1: (header.format("b.py", "other()") + "+    x = total\n", {"b.py"}),
                    2: (header.format("c.py", "third()") + "+    return None\n", {"c.py"}), 3: (header.format("c.py", "fourth()") + "+    pass\n", {"c.py"})})
    assert r.shares(0, 1)  # the name total
    assert not r.shares(0, 2)  # only keywords in common
    assert r.shares(2, 3)  # the same file


def test_a_task_is_written_for_a_generated_change():
    patch = b"+++ b/extra_01.py\n+from shop import price\n+def scale_01(values):\n+    return [v * 3 for v in values]\n+def again_01(*args):\n"
    text = witness.task_of(SimpleNamespace(kind="generated", patch=patch, id="gen-01"), {})
    assert "extra_01.py" in text and "times 3" in text and "`price` of `shop`" in text


def test_arms_of_a_stream_are_scored_on_the_same_conflicts(results):
    usage = {"usd": 0.001, "tokens": 100, "requests": 1}
    witness.append(witness.STREAMS, {"repo": "r", "changes": [["x/a", "real"], ["x/b", "real"], ["gen-00", "generated"]], "found": {"0,1": {}}, "shares": [[0, 1], [0, 2]],
                                     "streams": [{"size": 3, "number": 0, "order": [2, 0, 1]}], "seconds": {"base": 1, "changes": {"0": 1, "1": 1, "2": 1}, "pair_as_built": 1, "pair_cached": 0.1}})
    for pair, failed in (([0, 1], ["t"]), ([0, 2], []), ([1, 2], [])):
        witness.append(witness.TRUTH, {"repo": "r", "set": pair, "failed": failed, "hidden": []})
    test = {"pair": [0, 1], "failed": ["test_1"], "code": ""}
    witness.append(witness.W2, {"repo": "r", "arm": "all_patches", "key": [3, 0], "tests": [], "usage": usage})
    witness.append(witness.W2, {"repo": "r", "arm": "suspected", "key": [0, 1], "flag": True, "failed": ["test_1"], "probe": {"code": ""}, "usage": usage})
    for k, tests in ((1, []), (2, [test, {**test, "pair": [1, 2]}])):
        witness.append(witness.W2, {"repo": "r", "arm": "per_landing", "key": [3, k], "tests": tests, "usage": usage})
    for pair in ([0, 1], [0, 2], [1, 2]):
        witness.append(witness.W2, {"repo": "r", "arm": "every_pair", "key": pair, "flag": pair != [1, 2], "failed": [], "probe": {"code": ""}, "usage": usage})
    got = {r["arm"]: r for r in witness.per_stream()}
    assert {a: (r["found"], r["false"], r["calls"]) for a, r in got.items()} == {
        "b all patches": (0, 0, 1), "b named, no test": (0, 0, 1), "detector": (1, 0, 0), "c suspected": (1, 0, 1), "d per landing": (1, 1, 2), "a every pair": (1, 1, 3), "e shared name": (1, 1, 2)}
    assert got["c suspected"]["usd"] == pytest.approx(0.001 + 7 / 3600 * witness.CPU_HOUR)
    assert got["a every pair"]["usd"] == pytest.approx(0.003)


def test_the_order_of_repositories_is_seeded():
    rows = [{"repo": x} for x in "abcdef"]
    assert witness.intent_order(rows) == witness.intent_order(rows[::-1]) and stats.SEED == 20261226


def test_the_list_of_blind_repositories_is_not_read(monkeypatch):
    monkeypatch.setattr(cases, "BLIND", cases.BLIND)
    intent.keep_blind_closed()
    assert not cases.BLIND.exists()
