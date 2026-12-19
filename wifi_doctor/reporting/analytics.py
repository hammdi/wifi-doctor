"""Period analytics shared by the PDF report and the dashboard's Reports page.

Everything is derived from stored runs: no new measurements, no invented values. A
value that was never measured stays ``None`` with its status "unavailable" and the
reason the engine recorded. User-provided facts (router model, plan) are labelled as such.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from ..analysis import overall_health
from ..analysis.cca import CcaState, cca_state
from ..analysis.engine import bottlenecks
from ..analysis.health import Health
from ..analysis.recommendations import RETIRED, Solution, is_confirmed, issue_text, review_note, solutions
from ..analysis.timeofday import TodComparison, compare_periods, split_runs
from ..core import stats
from ..core.models import Dimension, Issue, RunResult, Severity, Status
from ..core.prefs import Preferences
from ..i18n import t
from ..optimization.catalogue import Entry, build_catalogue
from ..optimization.compare import Comparison, compare_runs
from ..optimization.plan import PlanStep, build_plan
from ..storage import Database
from .fmt import num


class NoData(ValueError):
    """The selected period contains no stored diagnostic run."""


@dataclass
class ReportSpec:
    """Everything needed to (re)build a report from the database."""
    run_ids: list[int]
    title: str = "Network Analysis Report"
    period_label: str = ""
    baseline_ids: list[int] = field(default_factory=list)
    after_ids: list[int] = field(default_factory=list)
    show_ssid: bool = False
    lang: str = "fr"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ReportSpec":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        known.setdefault("lang", "en")  # specs saved before v0.3 produced English reports
        return cls(**known)


@dataclass(frozen=True)
class KeyMetric:
    key: str
    module: str
    metric: str
    target: str | None
    unit: str
    better: str  # higher | lower | ""
    group: str

    def label(self, lang: str | None = None) -> str:
        return t(f"km.{self.key}", lang)


KEY_METRICS: list[KeyMetric] = [
    KeyMetric("dl_apple", "speed", "download_mbps", "", "Mbps", "higher", "speed"),
    KeyMetric("dl_cf", "speed", "cf_single_stream_mbps", "", "Mbps", "", "speed"),  # short transfer, never sustained
    KeyMetric("ul_apple", "speed", "upload_mbps", "", "Mbps", "higher", "speed"),
    KeyMetric("rtt_gw", "gateway", "rtt_median_ms", "gateway", "ms", "lower", "latency"),
    KeyMetric("jit_gw", "gateway", "jitter_ms", "gateway", "ms", "lower", "latency"),
    KeyMetric("loss_gw", "gateway", "loss_pct", "gateway", "%", "lower", "latency"),
    KeyMetric("rtt_inet", "latency", "rtt_median_ms", "1.1.1.1", "ms", "lower", "latency"),
    KeyMetric("jit_inet", "latency", "jitter_ms", "1.1.1.1", "ms", "lower", "latency"),
    KeyMetric("loss_inet", "latency", "loss_pct", "1.1.1.1", "%", "lower", "latency"),
    KeyMetric("rtt_inet_dl", "speed", "loaded_dl_rtt_ms", "internet", "ms", "lower", "load"),
    KeyMetric("rtt_inet_ul", "speed", "loaded_ul_rtt_ms", "internet", "ms", "lower", "load"),
    KeyMetric("loss_inet_dl", "speed", "loaded_dl_loss_pct", "internet", "%", "lower", "load"),
    KeyMetric("loss_inet_ul", "speed", "loaded_ul_loss_pct", "internet", "%", "lower", "load"),
    KeyMetric("queue_dl", "speed", "network_increase_dl_ms", "", "ms", "lower", "load"),
    KeyMetric("rssi", "wifi", "rssi_dbm", "", "dBm", "higher", "wifi"),
    KeyMetric("noise", "wifi", "noise_dbm", "", "dBm", "lower", "wifi"),
    KeyMetric("snr", "wifi", "snr_db", "", "dB", "higher", "wifi"),
    KeyMetric("phy", "wifi", "tx_rate_mbps", "", "Mbps", "higher", "wifi"),
    KeyMetric("cca", "wifi", "channel_utilisation_pct", "", "%", "lower", "wifi"),
    KeyMetric("dns_sys_c", "dns", "dns_cached_median_ms", "@system", "ms", "lower", "dns"),
    KeyMetric("dns_sys_u", "dns", "dns_uncached_median_ms", "@system", "ms", "lower", "dns"),
    KeyMetric("tcp_retx", "interface", "tcp_retransmit_pct", "", "%", "lower", "interface"),
]
KEY_BY_NAME = {k.key: k for k in KEY_METRICS}


@dataclass
class MetricSummary:
    spec: KeyMetric
    points: list[tuple[int, datetime, float]]  # (run_id, started_at, value)
    status: str  # measured | estimated | imported | unavailable
    reason: str = ""

    @property
    def values(self) -> list[float]:
        return [v for _, _, v in self.points]

    @property
    def median(self) -> float | None:
        return stats.median(self.values)

    @property
    def minimum(self) -> float | None:
        return min(self.values) if self.values else None

    @property
    def maximum(self) -> float | None:
        return max(self.values) if self.values else None

    @property
    def cv_pct(self) -> float | None:
        """Coefficient of variation of the per-run values, in % (absolute, so negative dBm works)."""
        if len(self.values) < 2:
            return None
        c = stats.cv([abs(v) for v in self.values])
        return None if c is None else 100 * c


@dataclass
class IssueSummary:
    issue: Issue  # most recent occurrence
    runs_with: int
    runs_total: int
    confirmed: bool
    solution: Solution | None

    @property
    def consistency(self) -> float:
        return self.runs_with / self.runs_total if self.runs_total else 0.0

    @property
    def under_review(self) -> bool:
        return self.issue.code in RETIRED

    @property
    def state(self) -> str:
        """CONFIRMED | SUSPECTED | UNDER REVIEW (the evidence labels used everywhere)."""
        if self.under_review:
            return "under_review"
        return "confirmed" if self.confirmed else "suspected"

    def review(self, lang: str | None = None) -> str:
        return review_note(self.issue.code, lang)

    def issue_title(self, lang: str | None = None) -> str:
        return issue_text(self.issue, "title", lang)

    def issue_text(self, field: str, lang: str | None = None) -> str:
        return issue_text(self.issue, field, lang)


@dataclass
class EnvRow:
    item: str                 # translation key (env.*)
    value: str                # language-neutral value (numbers, model names, addresses)
    status: str               # measured | estimated | unavailable | user-provided
    value_key: str = ""       # translation key used instead of ``value`` when set
    params: dict[str, Any] = field(default_factory=dict)

    def label(self, lang: str | None = None) -> str:
        return t(self.item, lang)

    def text(self, lang: str | None = None) -> str:
        if self.value_key:
            return t(self.value_key, lang, **self.params)
        return self.value


@dataclass
class Note:
    """A translatable sentence: key + parameters."""
    key: str
    params: dict[str, Any] = field(default_factory=dict)

    def text(self, lang: str | None = None) -> str:
        return t(self.key, lang, **self.params)


@dataclass
class QualityItem:
    kind: str        # error | note
    module: str
    run_ids: list[int]
    raw: str         # the engine's original (English) message, kept as stored

    def text(self, lang: str | None = None) -> str:
        from ..i18n.tech import note_text
        return note_text(self.raw, lang)


@dataclass
class ReportData:
    spec: ReportSpec
    generated_at: datetime
    runs: list[RunResult]
    latest: RunResult
    health: Health
    areas: dict[str, str]  # dimension -> ok | watch | problem
    metrics: dict[str, MetricSummary]
    issues: list[IssueSummary]
    observations: list[Issue]
    unavailable: list[tuple[str, str, str]]  # (module, metric, reason)
    environment: list[EnvRow]
    dns: list[dict[str, Any]]  # per resolver: cached / uncached / first medians across the period
    idle_vs_loaded: list[dict[str, Any]]
    comparison: list[Comparison] | None
    methodology: dict[str, Any]
    data_quality: list[QualityItem]
    hypotheses: list[Issue]
    caveats: list[Note]
    roadmap: list[Note]
    prefs: Preferences = field(default_factory=Preferences)
    tod: TodComparison | None = None
    plan: list[PlanStep] = field(default_factory=list)
    catalogue: list[Entry] = field(default_factory=list)
    ethernet: dict[str, Any] | None = None

    @property
    def lang(self) -> str:
        return self.spec.lang

    @property
    def under_review(self) -> list[IssueSummary]:
        return [i for i in self.issues if i.under_review]

    @property
    def period_start(self) -> datetime:
        return min(r.started_at for r in self.runs)

    @property
    def period_end(self) -> datetime:
        return max(r.finished_at or r.started_at for r in self.runs)

    @property
    def confirmed(self) -> list[IssueSummary]:
        return [i for i in self.issues if i.confirmed]

    @property
    def suspected(self) -> list[IssueSummary]:
        return [i for i in self.issues if not i.confirmed and not i.under_review]

    def summary(self) -> dict[str, Any]:
        """Key figures stored with each saved report, for tracking reports over time."""
        def med(k: str) -> float | None:
            m = self.metrics.get(k)
            return round(m.median, 3) if m and m.median is not None else None
        return {"health": self.health.level, "health_title": self.health.title, "runs": len(self.runs),
                "period_start": self.period_start.isoformat(), "period_end": self.period_end.isoformat(),
                "confirmed": len(self.confirmed), "suspected": len(self.suspected), "lang": self.lang,
                **{k: med(k) for k in ("dl_apple", "dl_cf", "ul_apple", "rtt_gw", "rtt_inet", "jit_inet",
                                       "loss_inet", "rssi", "snr", "dns_sys_u")}}


# --- builders --------------------------------------------------------------------------

def _measure(run: RunResult, km: KeyMetric):
    mod = run.module(km.module)
    if mod is None:
        return None
    target = km.target
    if target == "@system":
        target = run.context.dns_servers[0] if run.context.dns_servers else None
        if target is None:
            return None
    return mod.get(km.metric, target)


def metric_summary(runs: list[RunResult], km: KeyMetric) -> MetricSummary:
    points, statuses, reasons = [], [], []
    for r in runs:
        m = _measure(r, km)
        if m is None:
            continue
        if m.available and m.numeric is not None:
            points.append((r.run_id or 0, r.started_at, float(m.numeric)))
            statuses.append(str(m.status))
        else:
            reasons.append(m.detail or "not measured")
    if points:
        status = "estimated" if "estimated" in statuses else "measured"
        return MetricSummary(km, points, status)
    return MetricSummary(km, [], "unavailable", reasons[0] if reasons else "not measured in the selected runs")


def cca_summary(km: KeyMetric, cca: CcaState) -> MetricSummary:
    """Channel utilisation comes from the manual captures, never from the diagnostic runs."""
    if cca.available:
        return MetricSummary(km, list(cca.points), "imported")
    return MetricSummary(km, [], "unavailable", CCA_REASONS.get(cca.state, CCA_REASONS["not_imported"]))


CCA_REASONS = {
    "not_imported": "airtime utilisation (CCA) needs `sudo wdutil info` (manual import)",
    "unsupported": "this wdutil output has no CCA line",
    "invalid": "value has an unexpected unit in wdutil output",
}


def _areas(latest: RunResult) -> dict[str, str]:
    out = {}
    for dim, issue in bottlenecks(latest.issues).items():
        if issue is None or issue.severity == Severity.INFO:
            out[str(dim)] = "ok"
        elif issue.severity >= Severity.MEDIUM:
            out[str(dim)] = "problem"
        else:
            out[str(dim)] = "watch"
    return out


def area_counts(areas: dict[str, str]) -> Counter:
    return Counter(areas.values())


def _issues(runs: list[RunResult], latest: RunResult) -> tuple[list[IssueSummary], list[Issue]]:
    seen: dict[str, Issue] = {}
    count: Counter = Counter()
    for r in sorted(runs, key=lambda r: r.started_at):
        for i in r.issues:
            seen[i.code] = i  # keep the most recent occurrence
        count.update({i.code for i in r.issues})
    sol = {s.issue.code: s for s in solutions(list(seen.values()))}
    out, obs = [], []
    for code, issue in seen.items():
        if issue.severity == Severity.INFO and code not in sol:
            obs.append(issue)
            continue
        out.append(IssueSummary(issue, count[code], len(runs), is_confirmed(issue, count[code] / len(runs), len(runs)),
                                sol.get(code)))
    order = {"confirmed": 0, "suspected": 1, "under_review": 2}
    out.sort(key=lambda s: (order[s.state], s.solution.priority if s.solution else 99, s.issue.code))
    return out, obs


def _env(latest: RunResult, prefs: Preferences, show_ssid: bool, cca: MetricSummary) -> list[EnvRow]:
    ctx = latest.context
    w = latest.module("wifi")

    def wv(item: str, metric: str, fmt: str = "{}", unit: str = "") -> EnvRow | None:
        m = w.get(metric) if w else None
        if m is None:
            return None
        if not m.available:
            return EnvRow(item, "", "unavailable", "env.unavailable_reason", {"detail": m.detail or ""})
        v = m.value
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return EnvRow(item, fmt.format(v) + (f" {unit}" if unit else ""), str(m.status))

    rows: list[EnvRow] = []
    if prefs.router_model:
        rows.append(EnvRow("env.router_model", prefs.router_model, "user-provided"))
        if prefs.router_model_source:
            rows.append(EnvRow("env.router_source", prefs.router_model_source, "user-provided"))
    else:
        rows.append(EnvRow("env.router_model", "", "unavailable", "env.router_unknown"))
    conn = prefs.connection_type
    if conn in ("fibre", "dsl", "cable", "mobile", "satellite", "other"):
        rows.append(EnvRow("env.connection_type", "", "user-provided", f"conn.{conn}"))
    elif conn:
        rows.append(EnvRow("env.connection_type", conn, "user-provided"))
    else:
        rows.append(EnvRow("env.connection_type", "", "unavailable", "env.connection_unknown"))
    if prefs.plan_down_mbps or prefs.plan_up_mbps:
        rows.append(EnvRow("env.plan", f"{num(prefs.plan_down_mbps) if prefs.plan_down_mbps else '?'} / "
                                       f"{num(prefs.plan_up_mbps) if prefs.plan_up_mbps else '?'} Mbps", "user-provided"))
    else:
        rows.append(EnvRow("env.plan", "", "unavailable", "env.plan_unknown"))
    rows.append(EnvRow("env.interface", "", "measured", "env.interface_value",
                       {"iface": ctx.interface or "—", "kind_t": "env.wifi" if ctx.is_wifi else "env.not_wifi"}))
    if ctx.ssid:
        rows.append(EnvRow("env.ssid", ctx.ssid, "measured") if show_ssid else
                    EnvRow("env.ssid", "", "measured", "env.ssid_hidden"))
    for item, metric, fmt, unit in (("env.band", "band", "{} GHz", ""), ("env.channel", "channel", "{}", ""),
                                    ("env.width", "channel_width_mhz", "{}", "MHz"),
                                    ("env.phy_mode", "phy_mode", "{}", ""), ("env.security", "security", "{}", ""),
                                    ("env.rssi", "rssi_dbm", "{}", "dBm"), ("env.noise", "noise_dbm", "{}", "dBm"),
                                    ("env.snr", "snr_db", "{}", "dB"), ("env.phy", "tx_rate_mbps", "{}", "Mbps")):
        row = wv(item, metric, fmt, unit)
        if row is not None:
            rows.append(row)
    rows.append(EnvRow("env.cca", f"{num(cca.median)} % (n = {len(cca.values)})", "imported") if cca.values else
                EnvRow("env.cca", "", "unavailable", "env.unavailable_reason", {"detail": cca.reason}))
    rows += [EnvRow("env.gateway", ctx.gateway or "—", "measured" if ctx.gateway else "unavailable"),
             EnvRow("env.subnet", ctx.cidr or "—", "measured" if ctx.cidr else "unavailable"),
             EnvRow("env.dns", ", ".join(ctx.dns_servers) or "—", "measured" if ctx.dns_servers else "unavailable"),
             EnvRow("env.macos", ctx.os_version or "—", "measured" if ctx.os_version else "unavailable")]
    return rows


def _dns(runs: list[RunResult]) -> list[dict[str, Any]]:
    resolvers: dict[str, dict[str, list[float]]] = {}
    system = set()
    for r in runs:
        mod = r.module("dns")
        if mod is None:
            continue
        if r.context.dns_servers:
            system.add(r.context.dns_servers[0])
        for m in mod.measurements:
            if m.metric in ("dns_cached_median_ms", "dns_uncached_median_ms", "dns_first_median_ms") \
                    and m.available and m.numeric is not None:
                resolvers.setdefault(m.target, {}).setdefault(m.metric, []).append(float(m.numeric))
    out = []
    for res, vals in resolvers.items():
        out.append({"resolver": res, "system": res in system,
                    "cached_ms": stats.median(vals.get("dns_cached_median_ms", [])),
                    "uncached_ms": stats.median(vals.get("dns_uncached_median_ms", [])),
                    "first_ms": stats.median(vals.get("dns_first_median_ms", [])),
                    "runs": max((len(v) for v in vals.values()), default=0)})
    return sorted(out, key=lambda d: (not d["system"], d["uncached_ms"] if d["uncached_ms"] is not None else 1e9))


def _idle_loaded(runs: list[RunResult]) -> list[dict[str, Any]]:
    out = []
    for target in ("gateway", "internet"):
        row: dict[str, Any] = {"target": target}
        for key, metric in (("idle_ms", "idle_rtt_ms"), ("download_ms", "loaded_dl_rtt_ms"),
                            ("upload_ms", "loaded_ul_rtt_ms"), ("loss_dl_pct", "loaded_dl_loss_pct"),
                            ("loss_ul_pct", "loaded_ul_loss_pct")):
            vals = [r.module("speed").value(metric, target) for r in runs if r.module("speed")]
            row[key] = stats.median([v for v in vals if v is not None])
        if any(v is not None for k, v in row.items() if k != "target"):
            out.append(row)
    return out


def _unavailable(runs: list[RunResult]) -> list[tuple[str, str, str]]:
    seen: dict[tuple[str, str], str] = {}
    for r in runs:
        for name, mod in r.modules.items():
            for m in mod.measurements:
                if m.status == Status.UNAVAILABLE and m.metric != "module_status":
                    seen.setdefault((name, m.metric), m.detail or "not measured")
    return [(mod, metric, reason) for (mod, metric), reason in sorted(seen.items())]


def _methodology(runs: list[RunResult]) -> dict[str, Any]:
    pings = dns_q = speed_rounds = wifi_snapshots = 0
    for r in runs:
        for name, mod in r.modules.items():
            for m in mod.measurements:
                if m.metric == "rtt_median_ms" and name in ("gateway", "latency") and m.n:
                    pings += m.n
                if m.metric == "rssi_dbm" and m.n:
                    wifi_snapshots += m.n
                if name == "dns" and m.metric in ("dns_cached_median_ms", "dns_uncached_median_ms") and m.n:
                    dns_q += m.n
        sp = r.module("speed")
        if sp and sp.facts.get("rounds"):
            speed_rounds += int(sp.facts["rounds"])
    hours = sorted({r.started_at.astimezone().hour for r in runs})
    return {"runs": len(runs), "labels": sorted({r.label for r in runs}), "profiles": sorted({r.profile for r in runs}),
            "interfaces": sorted({r.context.interface or "—" for r in runs}), "pings": pings, "dns_queries": dns_q,
            "speed_rounds": speed_rounds, "wifi_snapshots": wifi_snapshots, "hours": hours,
            "modules": sorted({m for r in runs for m in r.modules})}


def _data_quality(runs: list[RunResult]) -> list[QualityItem]:
    """Collection errors and data-quality notes, identical messages grouped with their runs."""
    seen: dict[tuple[str, str, str], list[int]] = {}
    for r in runs:
        for name, mod in r.modules.items():
            for kind, items in (("error", mod.errors), ("note", mod.notes)):
                for x in items:
                    seen.setdefault((kind, name, x), []).append(r.run_id or 0)
    return [QualityItem(kind, name, ids, text)
            for (kind, name, text), ids in sorted(seen.items(), key=lambda kv: (kv[0][0] != "error", kv[0][1]))]


def _caveats(metrics: dict[str, MetricSummary]) -> list[Note]:
    out = []
    if metrics["dl_cf"].values:
        out.append(Note("cav.short_transfer"))
    if any(m.values for k, m in metrics.items() if k.startswith("loss_inet_")):
        out.append(Note("cav.icmp_loss"))
    out.append(Note("cav.pings_not_independent"))
    out.append(Note("cav.thresholds"))
    return out


def _roadmap(data_runs: list[RunResult], plan: list[PlanStep], unavailable: list[tuple[str, str, str]],
             issues: list[IssueSummary]) -> list[Note]:
    steps: list[Note] = []
    if len(data_runs) < 3:
        steps.append(Note("road.more_runs"))
    for p in plan:
        if p.status in ("todo", "waiting"):
            steps.append(Note("road.step", {"n": p.order, "step_t": f"opt.{p.spec.key}.title"}))
    if any(metric == "channel_utilisation_pct" for _, metric, _ in unavailable):
        steps.append(Note("road.wdutil"))
    if any(s.state == "suspected" and str(s.issue.confidence) == "low" for s in issues):
        steps.append(Note("road.confirm_suspected"))
    return steps


def _ethernet(runs: list[RunResult]) -> dict[str, Any] | None:
    wired = [r for r in runs if not r.context.is_wifi and r.module("speed")]
    if not wired:
        return None
    wifi = [r for r in runs if r.context.is_wifi and r.module("speed")]
    def med(rs: list[RunResult], metric: str) -> float | None:
        return stats.median([v for r in rs if (v := r.module("speed").value(metric)) is not None])
    return {"wired_runs": [r.run_id for r in wired], "wifi_runs": [r.run_id for r in wifi],
            "wired_dl": med(wired, "download_mbps"), "wifi_dl": med(wifi, "download_mbps"),
            "wired_ul": med(wired, "upload_mbps"), "wifi_ul": med(wifi, "upload_mbps")}


def build_report_data(db: Database, spec: ReportSpec, *, generated_at: datetime, prefs: Preferences) -> ReportData:
    runs = [r for r in (db.load_run(i) for i in sorted(set(spec.run_ids))) if r is not None]
    runs = [r for r in runs if set(r.modules) != {"wifi_privileged"}]
    if not runs:
        raise NoData("No diagnostic runs in the selected period.")
    runs.sort(key=lambda r: r.started_at)
    latest = runs[-1]
    metrics = {k.key: metric_summary(runs, k) for k in KEY_METRICS}
    cca = cca_state(db.wdutil_imports(), runs)
    metrics["cca"] = cca_summary(KEY_BY_NAME["cca"], cca)
    issues, obs = _issues(runs, latest)
    unavailable = [u for u in _unavailable(runs) if u[1] != "channel_utilisation_pct"]
    if not cca.available:
        unavailable.append(("wifi", "channel_utilisation_pct", metrics["cca"].reason))
    meth = _methodology(runs)
    comparison = None
    if spec.baseline_ids and spec.after_ids:
        comparison = compare_runs(db, sorted(set(spec.baseline_ids)), sorted(set(spec.after_ids)))
    hypotheses = [s.issue for s in issues if s.state == "suspected"]
    day, evening = split_runs(runs)
    tod = compare_periods(day, evening) if day and evening else None
    plan = build_plan(runs, prefs, cca=cca)
    cat = build_catalogue(runs, prefs, plan, cca=cca)
    return ReportData(
        spec=spec, generated_at=generated_at, runs=runs, latest=latest, health=overall_health(latest),
        areas=_areas(latest), metrics=metrics, issues=issues, observations=obs, unavailable=unavailable,
        environment=_env(latest, prefs, spec.show_ssid, metrics["cca"]), dns=_dns(runs), idle_vs_loaded=_idle_loaded(runs),
        comparison=comparison, methodology=meth, data_quality=_data_quality(runs), hypotheses=hypotheses,
        caveats=_caveats(metrics), roadmap=_roadmap(runs, plan, unavailable, issues), prefs=prefs, tod=tod,
        plan=plan, catalogue=cat, ethernet=_ethernet(runs))


DIMENSION_ORDER = [str(d) for d in Dimension if d != Dimension.MEASUREMENT]
AREA_KEYS = {"throughput": "area.throughput", "latency under load": "area.load",
             "idle latency & stability": "area.latency", "wi-fi link": "area.wifi", "dns": "area.dns",
             "local network": "area.local", "measurement quality": "area.measurement"}


def area_name(dimension: str, lang: str | None = None) -> str:
    return t(AREA_KEYS.get(str(dimension), "area.measurement"), lang)
