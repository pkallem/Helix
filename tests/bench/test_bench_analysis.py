import hashlib
import json

import pytest

from helix.bench import cases, provenance, report, stats
from helix.bench.cases import load_cases
from helix.bench.validate import fingerprint

scipy_stats = pytest.importorskip("scipy.stats")


@pytest.mark.parametrize("k, n", [(0, 5), (3, 19), (7, 7)])
def test_clopper_pearson(k, n):
    ref = scipy_stats.binomtest(k, n).proportion_ci(method="exact")
    assert stats.clopper_pearson(k, n) == pytest.approx((ref.low, ref.high), abs=1e-9)


def test_paired_tests():
    d = [1.0, 2, -3, 4, 5, 6.5]
    assert stats.wilcoxon(d) == pytest.approx(scipy_stats.wilcoxon(d).pvalue)
    x, y = [True] * 6 + [False], [False] * 6 + [False]
    assert stats.mcnemar(x, y) == pytest.approx(2 / 2**6)
    assert stats.holm([0.04, 0.01]) == [0.04, 0.02]


def test_ranking_metrics():
    rows = [(0.9, True), (0.5, True), (0.5, False), (0.0, False)]
    assert stats.auroc(rows) == pytest.approx(0.875)
    assert stats.average_precision(rows) == pytest.approx(0.5 + 0.5 * 2 / 3)


def test_bootstrap_is_reproducible_and_clusters_are_wider():
    rows = [{"v": i % 2, "g": i % 2} for i in range(20)]

    def mean(rs):
        return sum(r["v"] for r in rs) / len(rs)

    a = stats.bootstrap(rows, mean, 500)
    assert a == stats.bootstrap(rows, mean, 500)
    b = stats.cluster_bootstrap(rows, lambda r: r["g"], mean, 500)
    assert b[1] - b[0] > a[1] - a[0]


def test_power():
    assert stats.sign_test_power(20, 0.0001) < 0.01
    assert stats.sign_test_power(10, 1 - 1e-9) == pytest.approx(1)
    n, d = 36, stats.detectable(36)
    assert stats.sign_test_power(n, d) >= 0.8 > stats.sign_test_power(n, d - 0.002)


def test_versions_are_never_mixed():
    a, b = {"code": "1", "harness": "x"}, {"code": "2", "harness": "x"}
    assert provenance.one_version([a, a], "t") == a
    for rows in ([a, b], [a, {}]):
        with pytest.raises(ValueError):
            provenance.one_version(rows, "t")


def test_split_is_the_frozen_one():
    frozen = json.loads(provenance.SPLIT.read_text())
    for split in ("dev", "heldout"):
        assert {c.id: fingerprint(c) for c in load_cases(split)} == frozen[split]


def run(case, condition, ok, label="conflict", seconds=10.0):
    usage = {"tokens": 100, "usd": 0.01}
    return {"case": case, "condition": condition, "seed": 0, "label": label, "repo": case[0], "task_key": case, "complete": ok, "invalid": "", "solo_ok": {"a": True, "b": True}, "test_gap": {"arose": not ok, "caught": False},
            "regressions": [] if ok else ["t"], "conflict_tests_failed": [] if ok else ["t"], "reports": [], "invalidations": [], "wall_seconds": seconds, "verification_seconds": 1.0,
            "agents": {s: {"usage": usage, "first_done": {"tokens": 50}, "rounds": 1, "state": "landed"} for s in "ab"}}


def test_condition_metrics():
    rows = [run("x1", "helix", True), run("y2", "helix", False), run("z3", "helix", True, "control")]
    base = {(r["case"], 0): {**r, "wall_seconds": 20.0, "complete": True} for r in rows}
    m = report.condition_stats(rows, base)
    assert m["completion"]["value"] == pytest.approx(2 / 3)
    assert m["completion_conflicts"]["value"] == 0.5
    assert m["rework_tokens_share"]["value"] == 0.5
    assert m["speedup"]["value"] == pytest.approx(2)
    assert m["speedup_both_complete"]["n"] == 2
    d = report.contrast(rows + [run("x1", "merge_queue", False), run("y2", "merge_queue", False)], "helix", "merge_queue")
    assert (d["value"], d["better"], d["worse"], d["p"]) == (0.5, 1, 0, 1.0)


def test_caught_early_means_before_the_second_agent_finished():
    r = run("x1", "helix", True)
    r["agents"]["a"]["first_done"]["seconds"], r["agents"]["b"]["first_done"]["seconds"] = 5, 9
    assert not report.caught_early(r)
    assert report.caught_early({**r, "reports": [{"at": 7, "how": "notice"}]})
    assert not report.caught_early({**r, "reports": [{"at": 9.5, "how": "needs_revision"}]})


def test_a_changed_blind_set_is_refused(tmp_path, monkeypatch):
    f = tmp_path / "cases" / "x" / "a.patch"
    f.parent.mkdir(parents=True)
    f.write_text("one")
    digest = hashlib.sha256(b"cases/x/a.patch\0" + hashlib.sha256(b"one").digest()).hexdigest()
    (tmp_path / "SEAL.json").write_text(json.dumps({"sha256": digest, "files": 1}))
    monkeypatch.setattr(cases, "BLIND", tmp_path)
    assert cases.check_seal() == digest
    f.write_text("two")
    with pytest.raises(ValueError):
        cases.check_seal()


def test_gap_cases_are_chosen_by_the_uncoordinated_condition():
    rows = [run("x1", "independent", False), run("y2", "independent", True), run("x1", "helix", True), run("y2", "helix", False),
            run("x1", "merge_queue", False), run("y2", "merge_queue", True)]
    g = report.gap(rows)["missed_cases"]
    assert g["cases"] == ["x1"]
    assert g["C7_against_C8"]["value"] == 1 and g["C7_against_C8"]["n"] == 1
