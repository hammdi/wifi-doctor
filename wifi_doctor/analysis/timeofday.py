"""Daytime versus evening comparison (M2).

Each diagnostic run contributes one value per metric (its own median over many pings or
rounds), so the unit of comparison is the *run*, never the individual ping: pings within one
run share the same conditions and are not independent.

With 3–4 runs per period an exact two-sided Mann-Whitney test cannot reach p < 0.05 even
when every evening run is worse than every daytime run (smallest possible p: 0.1 for 3 vs 3,
0.057 for 4 vs 3). The comparison therefore reports, for every metric:

- the run-level medians and ranges of both periods;
- the difference and whether it exceeds the practical minimum of the existing comparison
  engine (``optimization.compare.DEFAULT_SPECS``);
- whether the two ranges overlap;
- the exact p-value and the smallest p-value the sample sizes allow.

Verdicts: ``insufficient data`` (fewer than ``min_runs`` runs on a side), ``significant``
(Holm-adjusted p < 0.05 and above the practical minimum), ``consistent difference`` (above the
practical minimum and no overlap of the ranges, but not statistically significant: a
suggestion to re-test, not a conclusion), ``no meaningful difference`` (below the practical
minimum) and ``inconclusive`` (otherwise).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from ..core import stats
from ..core.models import RunResult
from ..optimization.compare import holm_adjust

DAY_HOURS = range(8, 19)        # 08:00–18:59 local time
EVENING_HOURS = range(19, 24)   # 19:00–23:59 (peak usage in most homes: 20:00–23:00)


@dataclass(frozen=True)
class TodMetric:
    key: str
    module: str
    metric: str
    target: str          # "" | "gateway" | "internet" | "1.1.1.1" | "@system"
    better: str
    min_change: float
    unit: str


TOD_METRICS: list[TodMetric] = [
    TodMetric("dl_apple", "speed", "download_mbps", "", "higher", 2.0, "Mbps"),
    TodMetric("ul_apple", "speed", "upload_mbps", "", "higher", 1.0, "Mbps"),
    TodMetric("rtt_inet", "latency", "rtt_median_ms", "1.1.1.1", "lower", 1.0, "ms"),
    TodMetric("rtt_gw", "gateway", "rtt_median_ms", "gateway", "lower", 1.0, "ms"),
    TodMetric("jit_inet", "latency", "jitter_ms", "1.1.1.1", "lower", 1.0, "ms"),
    TodMetric("loss_inet", "latency", "loss_pct", "1.1.1.1", "lower", 0.5, "%"),
    TodMetric("rtt_inet_dl", "speed", "loaded_dl_rtt_ms", "internet", "lower", 10.0, "ms"),
    TodMetric("rtt_inet_ul", "speed", "loaded_ul_rtt_ms", "internet", "lower", 10.0, "ms"),
    TodMetric("loss_inet_dl", "speed", "loaded_dl_loss_pct", "internet", "lower", 0.5, "%"),
    TodMetric("loss_inet_ul", "speed", "loaded_ul_loss_pct", "internet", "lower", 0.5, "%"),
    TodMetric("dns_sys_u", "dns", "dns_uncached_median_ms", "@system", "lower", 10.0, "ms"),
    TodMetric("dns_sys_c", "dns", "dns_cached_median_ms", "@system", "lower", 3.0, "ms"),
    TodMetric("rssi", "wifi", "rssi_dbm", "", "higher", 2.0, "dBm"),
    TodMetric("phy", "wifi", "tx_rate_mbps", "", "higher", 20.0, "Mbps"),
]


def period_of(ts: datetime) -> str:
    """Local-time period of a run start (accepts datetime or pandas Timestamp)."""
    if hasattr(ts, "to_pydatetime"):
        ts = ts.to_pydatetime()
    h = ts.astimezone().hour
    if h in DAY_HOURS:
        return "day"
    if h in EVENING_HOURS:
        return "evening"
    return "night"


def run_value(run: RunResult, m: TodMetric) -> float | None:
    mod = run.module(m.module)
    if mod is None:
        return None
    target = m.target
    if target == "@system":
        if not run.context.dns_servers:
            return None
        target = run.context.dns_servers[0]
    meas = mod.get(m.metric, target)
    return float(meas.numeric) if meas is not None and meas.available and meas.numeric is not None else None


def min_p(n1: int, n2: int) -> float | None:
    """Smallest two-sided exact Mann-Whitney p-value possible with these sample sizes."""
    if n1 < 1 or n2 < 1:
        return None
    return min(1.0, 2 / math.comb(n1 + n2, n1))


@dataclass
class TodRow:
    spec: TodMetric
    day: list[tuple[int, float]]       # (run_id, value)
    evening: list[tuple[int, float]]
    p_value: float | None = None
    p_adjusted: float | None = None
    verdict: str = "insufficient data"

    @property
    def day_values(self) -> list[float]:
        return [v for _, v in self.day]

    @property
    def evening_values(self) -> list[float]:
        return [v for _, v in self.evening]

    @property
    def day_median(self) -> float | None:
        return stats.median(self.day_values)

    @property
    def evening_median(self) -> float | None:
        return stats.median(self.evening_values)

    @property
    def change(self) -> float | None:
        d, e = self.day_median, self.evening_median
        return None if d is None or e is None else e - d

    @property
    def change_pct(self) -> float | None:
        d, c = self.day_median, self.change
        return None if c is None or not d else 100 * c / abs(d)

    @property
    def overlap(self) -> bool | None:
        if not self.day or not self.evening:
            return None
        return not (max(self.day_values) < min(self.evening_values) or
                    max(self.evening_values) < min(self.day_values))

    @property
    def min_possible_p(self) -> float | None:
        return min_p(len(self.day), len(self.evening))

    @property
    def direction(self) -> str:
        """better | worse | same, from the evening's point of view."""
        c = self.change
        if c is None or abs(c) < self.spec.min_change:
            return "same"
        good = c > 0 if self.spec.better == "higher" else c < 0
        return "better" if good else "worse"


@dataclass
class TodComparison:
    rows: list[TodRow]
    day_runs: list[int]
    evening_runs: list[int]
    min_runs: int

    @property
    def sufficient(self) -> bool:
        return len(self.day_runs) >= self.min_runs and len(self.evening_runs) >= self.min_runs

    @property
    def min_possible_p(self) -> float | None:
        return min_p(len(self.day_runs), len(self.evening_runs))

    def row(self, key: str) -> TodRow | None:
        return next((r for r in self.rows if r.spec.key == key), None)


def compare_periods(day: list[RunResult], evening: list[RunResult], *, min_runs: int = 3,
                    alpha: float = 0.05) -> TodComparison:
    rows: list[TodRow] = []
    for m in TOD_METRICS:
        d = [(r.run_id or 0, v) for r in day if (v := run_value(r, m)) is not None]
        e = [(r.run_id or 0, v) for r in evening if (v := run_value(r, m)) is not None]
        if not d and not e:
            continue
        row = TodRow(m, d, e)
        if len(d) >= min_runs and len(e) >= min_runs:
            mw = stats.mann_whitney_u(row.day_values, row.evening_values)
            row.p_value = mw[1] if mw else None
        rows.append(row)
    tested = [r for r in rows if r.p_value is not None]
    for r, adj in zip(tested, holm_adjust([r.p_value for r in tested])):
        r.p_adjusted = adj
    for r in rows:
        r.verdict = _verdict(r, min_runs, alpha)
    return TodComparison(rows, [r.run_id or 0 for r in day], [r.run_id or 0 for r in evening], min_runs)


def _verdict(r: TodRow, min_runs: int, alpha: float) -> str:
    if len(r.day) < min_runs or len(r.evening) < min_runs:
        return "insufficient data"
    if r.direction == "same":
        return "no meaningful difference"
    if r.p_adjusted is not None and r.p_adjusted < alpha:
        return "significant"
    if r.overlap is False:
        return "consistent difference"
    return "inconclusive"


def split_runs(runs: list[RunResult]) -> tuple[list[RunResult], list[RunResult]]:
    """Daytime and evening runs (night runs are left out); runs without a speed or latency module
    (e.g. a wdutil import) are ignored."""
    usable = [r for r in runs if r.module("speed") or r.module("latency")]
    day = [r for r in usable if period_of(r.started_at) == "day"]
    evening = [r for r in usable if period_of(r.started_at) == "evening"]
    return day, evening
