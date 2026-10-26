"""The pure half of the merge queue study, on small planted worlds whose outcomes are known by construction."""

import itertools
import random

import pytest

from helix.bench.queue import (
    OURS,
    Build,
    Queue,
    System,
    World,
    baselines,
    batching,
    conflicts,
    cost,
    execute,
    measure,
    name_pair,
    planted,
)

RATES = [0.01, 0.3, 0.6, 0.9]


def run(world, order, system, runners=1, risk=None):
    return measure(world, tuple(order), system, RATES, runners, risk=risk or {})


def perfect(world):
    return {m: 0.9 for m, *_ in world.smallest}


def test_serial_costs_one_full_build_per_change():
    w = planted(5, [(0, 1)])
    row = run(w, range(5), System("s", "serial", "full", 1))
    assert (row["executions"], row["time"], row["landed"], row["rejected"]) == (5, 5.0, 4, 1)


def test_a_clean_batch_is_one_build_for_everybody_who_batches():
    w = planted(16, [])
    for s in [System("b", "batch", "full", 16, "prefix"), System("o", "oracle", "full"), System("g", "RG-group", "full", locate="prefix")]:
        assert run(w, range(16), s)["time"] == 1.0


def test_halves_do_not_repeat_a_build_whose_failure_follows():
    w = planted(4, [(2, 3)])  # 0123 fails, 01 passes and lands; then 23 is known to fail: 2 passes, 3 is known to fail
    assert run(w, range(4), System("h", "batch", "full", 4, "halves"))["executions"] == 3


def test_probe_repeats_only_failed_tests():
    w = planted(16, [(3, 12)])
    row = run(w, range(16), System("p", "batch", "full", 16, "probe"))
    assert 2 < row["time"] < 2.1  # the failing batch, the rest, and a few runs of a single test


def test_risk_first_pays_for_one_suite_and_false_alarms_cost_nothing():
    w = planted(16, [(3, 12)])
    guided = System("r", "RG-first", "select")
    plain = run(w, range(16), System("b", "batch", "select", 16, "probe"))["time"]
    assert run(w, range(16), guided, risk=perfect(w))["time"] < 0.6 * plain
    clean = planted(16, [])
    alarms = {frozenset(x): 0.9 for x in itertools.combinations(range(16), 2)}
    one = run(clean, range(16), System("b", "batch", "select", 16))["time"]
    assert run(clean, range(16), guided, risk=alarms)["time"] == pytest.approx(one)
    # a detector that sees nothing falls back to the plain batch
    assert run(w, range(16), guided)["time"] == pytest.approx(plain)


def test_new_tests_first_find_the_conflict_with_few_tests():
    w = planted(16, [(3, 12)], touch=0.5)
    first, new = (run(w, range(16), System("r", f, "select"), risk=perfect(w)) for f in ("RG-first", "RG-new"))
    assert new["time"] < first["time"] and new["landed"] == first["landed"] == 15


def test_a_change_is_not_lost_when_its_partner_is_rejected():
    w = planted(3, [(0, 1), (1, 2)])  # 0 lands, so 1 cannot, and then nothing speaks against 2
    risk = {frozenset((1, 2)): 0.9, frozenset((0, 1)): 0.5}
    hasty, patient = (run(w, range(3), System("r", f, "select"), risk=risk) for f in ("RG-first", "RG-new"))
    assert (hasty["landed"], hasty["wrong"]) == (1, 1)
    assert (patient["landed"], patient["wrong"], patient["rejected"]) == (2, 0, 1)


def test_group_mode_keeps_a_suspected_pair_apart():
    w = planted(16, [(3, 12)])
    row = run(w, range(16), System("g", "RG-group", "full", locate="prefix"), risk=perfect(w))
    assert (row["executions"], row["landed"], row["wrong"]) == (2, 15, 0)


@pytest.mark.parametrize("runners", [1, 4])
def test_every_system_lands_a_sound_and_complete_trunk(runners):
    systems = [*baselines(), *OURS] if runners == 1 else [*baselines(["select"]), *OURS]
    for seed in range(4):
        rng = random.Random(seed)
        w = planted(8, rng.sample(list(itertools.combinations(range(8), 2)), seed), seed=seed)
        order = rng.sample(range(8), 8)
        for s in systems:
            row = run(w, order, s, runners, risk={**perfect(w), frozenset((0, 1)): 0.4})
            assert row["escaped"] == row["wrong"] == 0, s
            assert row["landed"] + row["rejected"] == 8
            assert row["named_right"] == row["rejected"], s


def test_more_runners_are_never_slower_and_speculation_is_paid_for():
    w = planted(8, [(1, 5)])
    serial = System("s", "serial", "full", 1)
    one, four, many = (run(w, range(8), serial, r) for r in (1, 4, 64))
    assert one["landed_all"] == 8 and one["landed_all"] > four["landed_all"] >= many["landed_all"]
    assert many["landed_all"] <= 3  # one round, a second after the failure
    assert one["time"] <= four["time"]


def test_a_stopped_build_costs_the_time_it_ran():
    """Two changes; the first fails after a tenth of a suite, and the build of both, started ahead, is stopped."""
    info = {"base": [f"t{k}" for k in range(8)], "added": [["a"], ["b"]], "removed": [[], []], "changes": [["0", "x"], ["1", "x"]],
            "affected": {**{f"t{k}": [1] for k in range(8)}, "a": [0], "b": [1]}, "textual": [], "pairs": []}
    w = World(info, {frozenset([0]): (frozenset({"a"}), frozenset())})
    out = execute(lambda q: batching(q, 1), lambda: Queue((0, 1), w, "select"), runners=2)
    # {0}: 1 of 9 tests. {0,1} on top of it: 9 of 10, stopped at 1/9. Then {1}: 9 of 9.
    assert out.executions == 3
    assert out.test_time == pytest.approx(1 / 9 + 1 / 9 + 1)


def test_the_partner_is_found_by_search_or_by_suspicion():
    w = planted(8, [(2, 7)])
    q = Queue(tuple(range(8)), w, "full", lambda i, j: 0.9 * ({i, j} == {2, 7}))
    reject = (7, tuple(range(7)), frozenset({"own7"}), None)
    assert name_pair(q, reject, True, None)[0] == 2
    assert name_pair(q, reject, True, None)[2] == 3
    assert name_pair(q, reject, True, 0.15)[::2] == (2, 1)


def test_selection_and_cost():
    w = planted(3, [(0, 1)], suite=100)
    trunk, both = frozenset([0]), frozenset([0, 1])
    chosen = w.select(both, trunk, "select")
    assert chosen == {t for t in w.tests(both) if 1 in w.affected[t]}
    assert w.select(both, trunk, "reuse") == {t for t in chosen if 0 in w.affected[t]}
    assert "own1" in w.select(both, trunk, "reuse")
    assert cost(w, Build(both, w.tests(both))) == 1 and cost(w, Build(both, frozenset())) == 0
    assert conflicts(w, range(3)) == [both]
