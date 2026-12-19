import math

import pytest

from wifi_doctor.core import stats


def test_median_mean_percentiles():
    v = [5, 1, 3, 2, 4]
    assert stats.median(v) == 3
    assert stats.median([1, 2, 3, 4]) == 2.5
    assert stats.mean(v) == 3
    assert stats.percentile(v, 0) == 1 and stats.percentile(v, 100) == 5
    assert stats.percentile([1, 2, 3, 4], 50) == 2.5
    assert stats.median([]) is None and stats.percentile([], 90) is None


def test_stdev_and_cv():
    assert stats.stdev([2, 4, 4, 4, 5, 5, 7, 9]) == pytest.approx(2.138, abs=1e-3)
    assert stats.stdev([1]) is None
    assert stats.cv([10, 10, 10]) == 0


def test_jitter_is_mean_abs_successive_difference():
    assert stats.jitter([10, 12, 11, 15]) == pytest.approx((2 + 1 + 4) / 3)
    assert stats.jitter([10]) is None


def test_loss_and_spikes():
    assert stats.loss_pct(100, 97) == 3
    assert stats.loss_pct(0, 0) is None
    assert stats.spike_pct([5] * 9 + [100]) == pytest.approx(10)


def test_ignores_none_and_nan():
    assert stats.median([1, None, float("nan"), 3]) == 2


def test_mann_whitney_exact_extremes():
    u, p = stats.mann_whitney_u([1, 2, 3], [4, 5, 6])
    assert u == 0
    assert p == pytest.approx(0.1)  # smallest possible two-sided p for 3 vs 3: 2/20
    _, p5 = stats.mann_whitney_u([1, 2, 3, 4, 5], [6, 7, 8, 9, 10])
    assert p5 == pytest.approx(2 / math.comb(10, 5))


def test_mann_whitney_identical_distributions_not_significant():
    _, p = stats.mann_whitney_u([1, 3, 5, 7], [2, 4, 6, 8])
    assert p > 0.5


def test_mann_whitney_large_samples_normal_approx_with_ties():
    a = [10] * 50 + [11] * 50
    b = [20] * 50 + [21] * 50
    _, p = stats.mann_whitney_u(a, b)
    assert p < 1e-10


def test_mann_whitney_small_samples_with_ties_are_exact():
    # complete separation with ties: the exact permutation p (2/35) — never below the smallest possible p
    _, p = stats.mann_whitney_u([-57.5, -57.5, -57.0, -55.0], [-48.0, -46.5, -41.5])
    assert abs(p - 2 / 35) < 1e-12
    _, p_all_tied = stats.mann_whitney_u([3, 3, 3], [3, 3, 3])
    assert p_all_tied == 1.0
