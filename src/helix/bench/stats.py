"""The statistics named in research/protocol.md, section 7. Standard library only, fixed seed."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence

SEED = 20261226
RESAMPLES = 10_000


def bootstrap(rows: Sequence, stat: Callable[[list], float | None], n: int = RESAMPLES,
              seed: int = SEED) -> tuple[float, float] | None:
    """95% percentile interval, resampling whole rows (cases). Resamples where ``stat`` is undefined are left out."""
    if not rows:
        return None
    rng, got = random.Random(seed), []
    for _ in range(n):
        v = stat(rng.choices(rows, k=len(rows)))
        if v is not None:
            got.append(v)
    if not got:
        return None
    got.sort()
    return got[int(0.025 * (len(got) - 1))], got[math.ceil(0.975 * (len(got) - 1))]


def cluster_bootstrap(rows: Sequence, key: Callable, stat: Callable[[list], float | None], n: int = RESAMPLES,
                      seed: int = SEED) -> tuple[float, float] | None:
    """As ``bootstrap``, but whole groups of related rows are drawn. Unreliable with few groups."""
    groups: dict = {}
    for r in rows:
        groups.setdefault(key(r), []).append(r)
    return bootstrap(list(groups.values()), lambda gs: stat([r for g in gs for r in g]), n, seed)


def sign_test_power(n: int, gain: float, loss: float = 0.0, alpha: float = 0.05) -> float:
    """Chance that the exact two-sided sign test rejects when, per case, one side alone succeeds with
    probability ``gain`` and the other alone with probability ``loss``."""
    total, moving = 0.0, gain + loss
    for d in range(1, n + 1):
        chance = math.comb(n, d) * moving**d * (1 - moving) ** (n - d)
        for b in range(d + 1):
            p = min(1.0, 2 * sum(math.comb(d, i) for i in range(min(b, d - b) + 1)) / 2**d)
            if p <= alpha and b > d - b:
                total += chance * math.comb(d, b) * (gain / moving) ** b * (loss / moving) ** (d - b)
    return total


def detectable(n: int, loss: float = 0.0, alpha: float = 0.05, power: float = 0.8) -> float | None:
    """Smallest difference in success rates (gain - loss) found with this power."""
    for i in range(1, int(1000 * (1 - loss))):
        if sign_test_power(n, loss + i / 1000, loss, alpha) >= power:
            return i / 1000
    return None


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float] | None:
    if n == 0:
        return None

    def tail(p: float, lo: int, hi: int) -> float:
        return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(lo, hi + 1))

    def solve(f) -> float:  # f rises from below 0 to above 0 on [0, 1]
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if f(mid) > 0 else (mid, hi)
        return (lo + hi) / 2

    low = 0.0 if k == 0 else solve(lambda p: tail(p, k, n) - alpha / 2)
    high = 1.0 if k == n else solve(lambda p: alpha / 2 - tail(p, 0, k))
    return low, high


def mcnemar(x: Sequence[bool], y: Sequence[bool]) -> float:
    """Two-sided exact p-value from the discordant pairs."""
    b = sum(p and not q for p, q in zip(x, y, strict=True))
    c = sum(q and not p for p, q in zip(x, y, strict=True))
    n = b + c
    return 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2**n)


def wilcoxon(d: Sequence[float]) -> float:
    """Two-sided signed-rank p-value; exact by enumeration of the rank-sum distribution, ties get mid-ranks."""
    d = [v for v in d if v]
    if not d:
        return 1.0
    order = sorted(range(len(d)), key=lambda i: abs(d[i]))
    rank2 = [0] * len(d)  # twice the rank, so that mid-ranks are whole numbers
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and abs(d[order[j + 1]]) == abs(d[order[i]]):
            j += 1
        for k in range(i, j + 1):
            rank2[order[k]] = i + j + 2
        i = j + 1
    ways = {0: 1}
    for r in rank2:
        new = dict(ways)
        for s, w in ways.items():
            new[s + r] = new.get(s + r, 0) + w
        ways = new
    plus = sum(r for r, v in zip(rank2, d, strict=True) if v > 0)
    small = min(plus, sum(rank2) - plus)
    return min(1.0, 2 * sum(w for s, w in ways.items() if s <= small) / 2 ** len(d))


def holm(ps: Sequence[float]) -> list[float]:
    out, worst = [0.0] * len(ps), 0.0
    for i, k in enumerate(sorted(range(len(ps)), key=lambda k: ps[k])):
        worst = max(worst, min(1.0, (len(ps) - i) * ps[k]))
        out[k] = worst
    return out


def auroc(rows: Sequence[tuple[float, bool]]) -> float | None:
    pos, neg = [s for s, y in rows if y], [s for s, y in rows if not y]
    if not pos or not neg:
        return None
    return sum((p > q) + 0.5 * (p == q) for p in pos for q in neg) / (len(pos) * len(neg))


def average_precision(rows: Sequence[tuple[float, bool]]) -> float | None:
    """Precision averaged over the positives; equal scores are taken together."""
    total = sum(y for _, y in rows)
    if not total:
        return None
    out, tp, seen = 0.0, 0, 0
    for score in sorted({s for s, _ in rows}, reverse=True):
        here = [y for s, y in rows if s == score]
        tp, seen = tp + sum(here), seen + len(here)
        out += sum(here) / total * tp / seen
    return out


def geometric_mean(xs: Sequence[float]) -> float | None:
    return math.exp(sum(map(math.log, xs)) / len(xs)) if xs else None
