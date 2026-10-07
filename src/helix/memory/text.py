"""Tokenizing and BM25 for short technical text. Small enough that an index is built per query."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable

_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_STOP = frozenset(["a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "in", "into", "is", "it", "its", "of", "on", "or", "so", "that", "the", "their", "then", "this", "to", "was", "we", "when", "which", "will", "with", "should", "must", "can", "not", "do", "does", "if", "add", "make", "use", "using"])


def tokenize(text: str) -> list[str]:
    """Lowercased words with identifiers split: ``getUserName`` and ``get_user_name`` give the same tokens."""
    out = []
    for w in _WORD.findall(text):
        w = w.lower()
        if w in _STOP or (len(w) < 2 and not w.isdigit()):
            continue
        # Light plural and verb folding, enough to match "refunds" and "refunded" with "refund".
        for suffix in ("ing", "ed", "es", "s"):
            if w.endswith(suffix) and len(w) - len(suffix) >= 4 and not w.endswith("ss"):
                w = w[: -len(suffix)]
                break
        out.append(w.removesuffix("e") if len(w) > 4 else w)
    return out


def bm25(query: str, docs: Iterable[list[str]], k1: float = 1.4, b: float = 0.6) -> list[float]:
    """Score of each tokenized document against the query; 0 means no shared term."""
    counts = [Counter(d) for d in docs]
    terms = set(tokenize(query))
    if not counts or not terms:
        return [0.0] * len(counts)
    sizes = [sum(c.values()) for c in counts]
    mean = sum(sizes) / len(sizes) or 1.0
    df = {t: sum(t in c for c in counts) for t in terms}
    idf = {t: math.log(1 + (len(counts) - n + 0.5) / (n + 0.5)) for t, n in df.items() if n}
    return [sum(w * c[t] * (k1 + 1) / (c[t] + k1 * (1 - b + b * size / mean)) for t, w in idf.items() if t in c)
            for c, size in zip(counts, sizes, strict=True)]
