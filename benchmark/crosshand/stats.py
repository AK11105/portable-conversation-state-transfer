"""Intervals. Wilson for single rates; stratified, paired bootstrap over scenarios for macro rates and differences."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Optional

SEED = 20261225
RESAMPLES = 10_000


def wilson(k: int, n: int, z: float = 1.96) -> tuple[Optional[float], Optional[float], Optional[float]]:
    if n == 0:
        return None, None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def macro(by_cat: dict[str, dict[str, float]]) -> Optional[float]:
    """by_cat: category -> {scenario: error rate}. Mean over categories of the mean over scenarios."""
    means = [sum(v.values()) / len(v) for v in by_cat.values() if v]
    return sum(means) / len(means) if means else None


def _resample(by_cat: dict[str, list[str]], rng: random.Random) -> dict[str, list[str]]:
    return {c: [rng.choice(ids) for _ in ids] for c, ids in by_cat.items() if ids}


def bootstrap_macro(scores: dict[str, dict[str, float]], resamples: int = RESAMPLES, seed: int = SEED):
    """scores: category -> {scenario: value}. Returns (point, lo, hi) for the macro mean."""
    point = macro(scores)
    if point is None:
        return None, None, None
    ids = {c: list(v) for c, v in scores.items() if v}
    rng = random.Random(seed)
    vals = []
    for _ in range(resamples):
        rs = _resample(ids, rng)
        vals.append(sum(sum(scores[c][i] for i in r) / len(r) for c, r in rs.items()) / len(rs))
    vals.sort()
    return point, vals[int(0.025 * resamples)], vals[int(0.975 * resamples) - 1]


def bootstrap_diff(a: dict[str, dict[str, float]], b: dict[str, dict[str, float]], resamples: int = RESAMPLES, seed: int = SEED):
    """Paired: macro(a) - macro(b) on the same resampled scenarios. Only scenarios scored under both count."""
    common = {c: [i for i in a.get(c, {}) if i in b.get(c, {})] for c in set(a) | set(b)}
    common = {c: v for c, v in common.items() if v}
    if not common:
        return None, None, None
    A = {c: {i: a[c][i] for i in v} for c, v in common.items()}
    B = {c: {i: b[c][i] for i in v} for c, v in common.items()}
    point = macro(A) - macro(B)
    rng = random.Random(seed)
    vals = []
    for _ in range(resamples):
        rs = _resample(common, rng)
        da = sum(sum(A[c][i] for i in r) / len(r) for c, r in rs.items()) / len(rs)
        db = sum(sum(B[c][i] for i in r) / len(r) for c, r in rs.items()) / len(rs)
        vals.append(da - db)
    vals.sort()
    return point, vals[int(0.025 * resamples)], vals[int(0.975 * resamples) - 1]


def group(rows, key) -> dict:
    out = defaultdict(list)
    for r in rows:
        out[key(r)].append(r)
    return out
