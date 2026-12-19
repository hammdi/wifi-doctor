"""Baseline vs post-change comparison with a significance test.

The unit of comparison is the diagnostic run: each run contributes one value (its own median or
aggregate), because pings or speed rounds inside one run are not independent observations.
An improvement is only reported when (a) both sides have at least 3 runs,
(b) a two-sided Mann-Whitney U test gives p < alpha, and (c) the change in
medians exceeds a practical minimum. Anything else is reported as "no significant
change" or "insufficient data" — never as an improvement.

When several metrics are compared at once (``compare_runs``), the p-values are
adjusted with the Holm-Bonferroni procedure before the verdict is decided.
Testing ~15 metrics at alpha = 0.05 would otherwise flag about one metric as
"improved" or "worse" in an A/A comparison of identical conditions purely by chance.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..core import stats
from ..storage.db import Database

SYSTEM_DNS = "@system_dns"


@dataclass(frozen=True)
class MetricSpec:
    module: str
    metric: str
    target: str
    label: str
    better: str  # "higher" | "lower"
    min_change: float  # smallest absolute change considered meaningful
    unit: str


DEFAULT_SPECS: list[MetricSpec] = [
    MetricSpec("speed", "download_mbps", "", "Download", "higher", 2.0, "Mbps"),
    MetricSpec("speed", "upload_mbps", "", "Upload", "higher", 1.0, "Mbps"),
    MetricSpec("speed", "loaded_dl_rtt_ms", "internet", "Internet RTT during download", "lower", 10.0, "ms"),
    MetricSpec("speed", "loaded_ul_rtt_ms", "internet", "Internet RTT during upload", "lower", 10.0, "ms"),
    MetricSpec("speed", "dl_responsiveness_rpm", "", "Responsiveness (download)", "higher", 20.0, "RPM"),
    MetricSpec("speed", "ul_responsiveness_rpm", "", "Responsiveness (upload)", "higher", 20.0, "RPM"),
    MetricSpec("gateway", "rtt_median_ms", "gateway", "Gateway RTT", "lower", 1.0, "ms"),
    MetricSpec("gateway", "jitter_ms", "gateway", "Gateway jitter", "lower", 1.0, "ms"),
    MetricSpec("gateway", "loss_pct", "gateway", "Gateway loss", "lower", 0.5, "%"),
    MetricSpec("latency", "rtt_median_ms", "1.1.1.1", "RTT to 1.1.1.1", "lower", 1.0, "ms"),
    MetricSpec("latency", "jitter_ms", "1.1.1.1", "Jitter to 1.1.1.1", "lower", 1.0, "ms"),
    MetricSpec("latency", "loss_pct", "1.1.1.1", "Loss to 1.1.1.1", "lower", 0.5, "%"),
    MetricSpec("dns", "dns_cached_median_ms", SYSTEM_DNS, "DNS cached (system resolver)", "lower", 3.0, "ms"),
    MetricSpec("dns", "dns_uncached_median_ms", SYSTEM_DNS, "DNS uncached (system resolver)", "lower", 10.0, "ms"),
    MetricSpec("wifi", "rssi_dbm", "", "Wi-Fi RSSI", "higher", 2.0, "dBm"),
    MetricSpec("wifi", "snr_db", "", "Wi-Fi SNR", "higher", 2.0, "dB"),
    MetricSpec("wifi", "tx_rate_mbps", "", "Wi-Fi PHY rate", "higher", 20.0, "Mbps"),
]


@dataclass
class Comparison:
    label: str
    unit: str
    better: str
    baseline_n: int
    after_n: int
    baseline_median: float | None
    after_median: float | None
    change: float | None
    change_pct: float | None
    p_value: float | None
    verdict: str  # improved | worse | no significant change | below practical threshold | insufficient data
    min_change: float | None = None
    module: str = ""
    metric: str = ""
    p_adjusted: float | None = None  # Holm-adjusted across the metrics of one comparison; the verdict uses this

    def to_dict(self) -> dict:
        return asdict(self)


def _verdict(c: Comparison, p: float | None, alpha: float) -> str:
    if p is None or p >= alpha:
        return "no significant change"
    if c.change is None or c.min_change is None or abs(c.change) < c.min_change:
        return "below practical threshold"
    good = c.change > 0 if c.better == "higher" else c.change < 0
    return "improved" if good else "worse"


def compare_values(spec: MetricSpec, before: list[float], after: list[float], *, alpha: float = 0.05,
                   min_n: int = 3) -> Comparison:
    """Compare one metric on its own (no multiple-comparison adjustment)."""
    bm, am = stats.median(before), stats.median(after)
    change = (am - bm) if bm is not None and am is not None else None
    pct = (100.0 * change / abs(bm)) if change is not None and bm not in (None, 0) else None
    c = Comparison(spec.label, spec.unit, spec.better, len(before), len(after), bm, am, change, pct, None,
                   "insufficient data", spec.min_change, spec.module, spec.metric)
    if len(before) >= min_n and len(after) >= min_n:
        mw = stats.mann_whitney_u(before, after)
        c.p_value = c.p_adjusted = mw[1] if mw else None
        c.verdict = _verdict(c, c.p_value, alpha)
    return c


def holm_adjust(p_values: list[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values (same order as the input)."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [1.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def adjust_family(comps: list[Comparison], *, alpha: float = 0.05) -> list[Comparison]:
    """Apply Holm's correction to every tested comparison and re-derive the verdicts in place."""
    tested = [c for c in comps if c.p_value is not None]
    for c, adj in zip(tested, holm_adjust([c.p_value for c in tested])):
        c.p_adjusted = adj
        c.verdict = _verdict(c, adj, alpha)
    return comps


def values_for(db: Database, run_ids: list[int], spec: MetricSpec) -> list[float]:
    """Pooled observations of a metric across runs (public: used by the dashboard)."""
    return _values(db, run_ids, spec)


def _values(db: Database, run_ids: list[int], spec: MetricSpec, *, per_run: bool = False) -> list[float]:
    get = db.run_values if per_run else db.values
    if spec.target != SYSTEM_DNS:
        return get(run_ids, spec.module, spec.metric, spec.target)
    out: list[float] = []
    for rid in run_ids:
        ctx = db.context_for(rid)
        if ctx and ctx.dns_servers:
            out.extend(get([rid], spec.module, spec.metric, ctx.dns_servers[0]))
    return out


def run_values_for(db: Database, run_ids: list[int], spec: MetricSpec) -> list[float]:
    """One value per run — what the statistical comparison uses."""
    return _values(db, run_ids, spec, per_run=True)


def compare_runs(db: Database, baseline: list[int], after: list[int],
                 specs: list[MetricSpec] | None = None) -> list[Comparison]:
    out = []
    for spec in specs or DEFAULT_SPECS:
        b, a = run_values_for(db, baseline, spec), run_values_for(db, after, spec)
        if not b and not a:
            continue
        out.append(compare_values(spec, b, a))
    return adjust_family(out)
