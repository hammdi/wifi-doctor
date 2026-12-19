"""Small, dependency-free statistics used throughout (and unit tested)."""

from __future__ import annotations

import itertools
import math
from typing import Sequence


def _clean(values: Sequence[float | None]) -> list[float]:
    return [float(v) for v in values if v is not None and not math.isnan(v)]


def median(values: Sequence[float | None]) -> float | None:
    v = sorted(_clean(values))
    if not v:
        return None
    mid = len(v) // 2
    return v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2


def mean(values: Sequence[float | None]) -> float | None:
    v = _clean(values)
    return sum(v) / len(v) if v else None


def stdev(values: Sequence[float | None]) -> float | None:
    """Sample standard deviation."""
    v = _clean(values)
    if len(v) < 2:
        return None
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def percentile(values: Sequence[float | None], p: float) -> float | None:
    """Linear-interpolated percentile, p in [0, 100]."""
    v = sorted(_clean(values))
    if not v:
        return None
    if len(v) == 1:
        return v[0]
    k = (len(v) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def iqr(values: Sequence[float | None]) -> float | None:
    a, b = percentile(values, 25), percentile(values, 75)
    return None if a is None or b is None else b - a


def cv(values: Sequence[float | None]) -> float | None:
    """Coefficient of variation (stdev / mean)."""
    m, s = mean(values), stdev(values)
    return None if m in (None, 0) or s is None else s / m


def jitter(rtts: Sequence[float | None]) -> float | None:
    """Mean absolute difference between consecutive received RTTs (RFC 3550-style)."""
    v = _clean(rtts)
    if len(v) < 2:
        return None
    return sum(abs(b - a) for a, b in zip(v, v[1:])) / (len(v) - 1)


def loss_pct(sent: int, received: int) -> float | None:
    if sent <= 0:
        return None
    return max(0.0, 100.0 * (sent - min(received, sent)) / sent)


def spike_pct(values: Sequence[float | None], *, factor: float = 2.0, min_abs: float = 10.0) -> float | None:
    """Share of samples above max(factor*median, median+min_abs)."""
    v = _clean(values)
    med = median(v)
    if med is None:
        return None
    thr = max(factor * med, med + min_abs)
    return 100.0 * sum(1 for x in v if x > thr) / len(v)


def summarize(values: Sequence[float | None]) -> dict[str, float | int | None]:
    v = _clean(values)
    return {
        "n": len(v),
        "min": min(v) if v else None,
        "median": median(v),
        "mean": mean(v),
        "p90": percentile(v, 90),
        "p95": percentile(v, 95),
        "max": max(v) if v else None,
        "stdev": stdev(v),
        "iqr": iqr(v),
    }


# --- Mann-Whitney U (two-sided) -------------------------------------------------

def _ranks(values: list[float]) -> tuple[list[float], bool]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    ties = False
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        if j > i:
            ties = True
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks, ties


def mann_whitney_u(a: Sequence[float], b: Sequence[float]) -> tuple[float, float] | None:
    """Return (U_a, two-sided p). Small samples use the exact permutation distribution of the
    observed (mid-)ranks, so ties are handled exactly too; large samples use the normal
    approximation with tie correction."""
    a, b = _clean(a), _clean(b)
    n1, n2 = len(a), len(b)
    if n1 == 0 or n2 == 0:
        return None
    ranks, ties = _ranks(a + b)
    r1 = sum(ranks[:n1])
    u1 = r1 - n1 * (n1 + 1) / 2
    if math.comb(n1 + n2, n1) <= 200_000:
        # exact: every way of assigning n1 of the pooled ranks to the first group is equally likely
        eps = 1e-9
        count_le = count_ge = total = 0
        for combo in itertools.combinations(ranks, n1):
            u = sum(combo) - n1 * (n1 + 1) / 2
            total += 1
            count_le += u <= u1 + eps
            count_ge += u >= u1 - eps
        p = min(1.0, 2 * min(count_le, count_ge) / total)
        return u1, p
    mu = n1 * n2 / 2
    n = n1 + n2
    tie_term = 0.0
    if ties:
        from collections import Counter
        tie_term = sum(t ** 3 - t for t in Counter(a + b).values() if t > 1)
    sigma = math.sqrt(n1 * n2 / 12 * ((n + 1) - tie_term / (n * (n - 1))))
    if sigma == 0:
        return u1, 1.0
    z = (abs(u1 - mu) - 0.5) / sigma  # continuity correction
    p = math.erfc(max(z, 0) / math.sqrt(2))
    return u1, min(1.0, p)
