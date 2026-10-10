"""Turning signals into one risk score.

``RuleRanker`` is the default: a noisy-or, so each signal is read as an independent chance that the
pair is incompatible and the score never falls when evidence is added::

    risk = 1 - prod(1 - weight_i * value_i)

The weights are hand-set priors. They order pairs; they are not calibrated probabilities.
``LearnedRanker`` replaces them with a logistic regression over the same signals. Nothing selects it
automatically: it has to be trained and passed to the detector.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from ..core.models import Signal

WEIGHTS: dict[str, float] = {
    # a use that breaks, or very nearly certainly breaks
    "removed_symbol_used": 0.95,
    "call_incompatible": 0.95,
    "removed_field_used": 0.85,
    "async_changed": 0.85,
    "assumption_violated": 0.80,
    "write_write": 0.75,
    "duplicate_key": 0.75,  # like write_write: both claim one thing
    "argument_meaning_changed": 0.75,
    # an interface the other side uses means something different
    "architecture": 0.60,
    "return_changed": 0.55,
    "default_changed": 0.50,
    "value_changed": 0.50,
    "schema_or_config_changed": 0.50,
    "interface_changed": 0.45,
    "import_cycle": 0.45,
    "intended_overlap": 0.45,
    "assumption_at_risk": 0.40,
    # behaviour moved underneath the other side
    "read_version_mismatch": 0.30,
    "runtime_dependency": 0.30,
    "shared_test": 0.30,
    "shared_caller": 0.20,
    "transitive_dependency": 0.20,
    "co_change": 0.12,
    # used only when the semantic graph is switched off
    "file_overlap": 0.50,
}


class Ranker(Protocol):
    def weight(self, name: str) -> float: ...
    def score(self, signals: list[Signal]) -> float: ...


def _strongest(signals: Iterable[Signal]) -> dict[str, Signal]:
    """One signal per name: ten changed calls to one function are not ten independent pieces of evidence."""
    best: dict[str, Signal] = {}
    for s in signals:
        if s.name not in best or s.value > best[s.name].value:
            best[s.name] = s
    return best


class RuleRanker:
    def __init__(self, weights: dict[str, float] | None = None):
        self.weights = {**WEIGHTS, **(weights or {})}
        if any(not 0 <= w <= 1 for w in self.weights.values()):
            raise ValueError("ranking weights must lie in [0, 1]")

    def weight(self, name: str) -> float:
        return self.weights.get(name, 0.0)

    def score(self, signals: list[Signal]) -> float:
        keep = 1.0
        for name, s in _strongest(signals).items():
            keep *= 1 - self.weight(name) * min(1.0, max(0.0, s.value))
        return round(1 - keep, 4)


class LearnedRanker:
    """L2-regularised logistic regression, fitted by batch gradient descent (no numpy needed)."""

    def __init__(self, coef: dict[str, float] | None = None, bias: float = 0.0):
        self.coef, self.bias = dict(coef or {}), bias

    def weight(self, name: str) -> float:
        return round(self.coef.get(name, 0.0), 4)

    @staticmethod
    def _features(signals: Iterable[Signal]) -> dict[str, float]:
        return {k: s.value for k, s in _strongest(signals).items()}

    def fit(self, samples: list[list[Signal]], labels: list[bool], l2: float = 0.01, rate: float = 1.0,
            steps: int = 1500) -> LearnedRanker:
        if len(samples) != len(labels):
            raise ValueError("one label per sample")
        if len(set(map(bool, labels))) < 2:
            raise ValueError("training needs both conflicting and compatible examples")
        rows = [self._features(s) for s in samples]
        names = sorted({n for r in rows for n in r})
        coef, bias, n = dict.fromkeys(names, 0.0), 0.0, len(rows)
        for _ in range(steps):
            grad, gb = dict.fromkeys(names, 0.0), 0.0
            for r, y in zip(rows, labels, strict=True):
                err = _sigmoid(bias + sum(coef[k] * v for k, v in r.items())) - bool(y)
                gb += err
                for k, v in r.items():
                    grad[k] += err * v
            bias -= rate * gb / n
            for k in names:
                coef[k] -= rate * (grad[k] / n + l2 * coef[k])
        self.coef, self.bias = coef, bias
        return self

    def score(self, signals: list[Signal]) -> float:
        z = self.bias + sum(self.coef.get(k, 0.0) * v for k, v in self._features(signals).items())
        return round(_sigmoid(z), 4)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps({"coef": self.coef, "bias": self.bias}, indent=1, sort_keys=True))

    @classmethod
    def load(cls, path: str | Path) -> LearnedRanker:
        d = json.loads(Path(path).read_text())
        return cls({str(k): float(v) for k, v in d["coef"].items()}, float(d["bias"]))


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z))
