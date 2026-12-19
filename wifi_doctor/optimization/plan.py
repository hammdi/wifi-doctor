"""Guided optimisation plan: ordered, evidence-driven experiments for this kind of network.

The order follows the principle "measure what you pay for and where the limit sits before
touching anything": enter the subscribed plan, compare, isolate Wi-Fi with an Ethernet test,
check time of day, then look at DNS, application traffic under load, SQM and the Wi-Fi channel
only when the evidence calls for it, and finally prepare an evidence file for the ISP if the
contract is not met. No step is applied by WiFi Doctor; every change is manual, one at a time,
with a rollback and a before/after measurement.

Hardware is never recommended before measurements show that the existing equipment is the
bottleneck (the SQM step stays "not needed" until loaded latency is confirmed by
application-level evidence).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..analysis.cca import MIN_CAPTURES, NOT_IMPORTED, CcaState
from ..analysis.thresholds import Thresholds, load_thresholds
from ..analysis.timeofday import split_runs
from ..core import stats
from ..core.models import Confidence, RunResult, Severity
from ..core.prefs import Preferences
from ..i18n import t
from ..reporting.fmt import num
from .compare import Comparison

TEXT_FIELDS = ("title", "hypothesis", "prereq", "steps", "rollback", "verify", "benefit")
STATUSES = ("todo", "done", "waiting", "blocked", "not_needed")
# A comparison verdict, mapped to the four experiment outcomes.
OUTCOMES = ("improved", "degraded", "no meaningful difference", "insufficient data")


@dataclass(frozen=True)
class StepDef:
    key: str
    benefit: str      # expected benefit: high | medium | low | unknown (qualitative, never a percentage)
    risk: str         # none | low | medium
    cost: str         # none | low | medium
    difficulty: str   # easy | moderate | advanced
    actor: str        # you | isp | you_isp
    reversible: bool
    primary: str = ""  # label of the main metric in optimization.compare.DEFAULT_SPECS


STEPS: list[StepDef] = [
    StepDef("plan_entry", "high", "none", "none", "easy", "you", True),
    StepDef("plan_compare", "high", "none", "none", "easy", "you", True, "Download"),
    StepDef("ethernet", "high", "none", "low", "moderate", "you", True, "Download"),
    StepDef("time_of_day", "medium", "none", "none", "easy", "you", True, "Download"),
    StepDef("dns", "low", "low", "none", "easy", "you", True, "DNS uncached (system resolver)"),
    StepDef("app_load", "medium", "none", "none", "moderate", "you", True, "Internet RTT during download"),
    StepDef("sqm", "medium", "medium", "medium", "advanced", "you", True, "Internet RTT during download"),
    StepDef("channel", "low", "medium", "none", "moderate", "you", True, "Wi-Fi SNR"),
    StepDef("isp_report", "high", "none", "none", "easy", "you_isp", True, "Download"),
]


@dataclass
class PlanStep:
    order: int
    spec: StepDef
    status: str
    evidence: str            # strong | moderate | weak | none
    status_key: str          # translation key of the status explanation
    params: dict[str, Any] = field(default_factory=dict)

    def text(self, fld: str, lang: str | None = None) -> str:
        return t(f"opt.{self.spec.key}.{fld}", lang, **self.params)

    def status_text(self, lang: str | None = None) -> str:
        return t(self.status_key, lang, **self.params)

    def key_link(self) -> str:
        """Dashboard page (url path) where this step is carried out or verified."""
        return {"plan_entry": "settings", "plan_compare": "speed", "ethernet": "experiments", "time_of_day": "history",
                "dns": "experiments", "app_load": "latency", "sqm": "latency", "channel": "wifi",
                "isp_report": "reports"}.get(self.spec.key, "")


def _median(runs: list[RunResult], module: str, metric: str, target: str | None = None) -> float | None:
    vals = []
    for r in runs:
        m = r.module(module)
        v = m.value(metric, target) if m else None
        if isinstance(v, (int, float)):
            vals.append(float(v))
    return stats.median(vals)


def _issue(runs: list[RunResult], prefix: str):
    """Most recent occurrence of an issue code (prefix match), if it still matters: present in the
    latest run that has issues, or in at least half of them. One atypical run must neither open
    nor close a step on its own when the others agree."""
    analysed = sorted((r for r in runs if r.issues), key=lambda r: r.started_at, reverse=True)
    found = [(n, i) for n, r in enumerate(analysed) if (i := next((i for i in r.issues if i.code.startswith(prefix)), None))]
    if found and (found[0][0] == 0 or 2 * len(found) >= len(analysed)):
        return found[0][1]
    return None


def build_plan(runs: list[RunResult], prefs: Preferences, thresholds: Thresholds | None = None,
               cca: CcaState = NOT_IMPORTED) -> list[PlanStep]:
    th = thresholds or load_thresholds()
    runs = [r for r in runs if set(r.modules) != {"wifi_privileged"}]
    wifi_runs = [r for r in runs if r.context.is_wifi]
    wired_runs = [r for r in runs if not r.context.is_wifi and r.module("speed")]
    dl = _median(wifi_runs or runs, "speed", "download_mbps")
    ul = _median(wifi_runs or runs, "speed", "upload_mbps")
    out: list[PlanStep] = []

    def add(spec: StepDef, status: str, evidence: str, key: str, **params: Any) -> None:
        out.append(PlanStep(len(out) + 1, spec, status, evidence, key, params))

    by = {s.key: s for s in STEPS}
    plan_dn, plan_up = prefs.plan_down_mbps, prefs.plan_up_mbps
    # 1. plan
    if plan_dn or plan_up:
        add(by["plan_entry"], "done", "strong", "opt.st.plan_entered", down=num(plan_dn), up=num(plan_up))
    else:
        add(by["plan_entry"], "todo", "none", "opt.st.plan_missing")
    # 2. compare with plan
    ratio = 100 * dl / plan_dn if dl and plan_dn else None
    if ratio is None:
        add(by["plan_compare"], "blocked", "none", "opt.st.need_plan" if not plan_dn else "opt.st.need_runs")
    else:
        ok = ratio >= th.ex_plan_good_pct
        add(by["plan_compare"], "done", "strong" if len(runs) >= 3 else "moderate",
            "opt.st.plan_ok" if ok else "opt.st.plan_below", dl=num(dl), plan=num(plan_dn), pct=f"{ratio:.0f}",
            ul=num(ul), plan_up=num(plan_up))
    # 3. Ethernet vs Wi-Fi
    if len(wired_runs) >= 3 and len(wifi_runs) >= 3:
        wdl = _median(wired_runs, "speed", "download_mbps")
        add(by["ethernet"], "done", "strong", "opt.st.ethernet_done", wired=num(wdl), wifi=num(dl),
            n_wired=len(wired_runs), n_wifi=len(wifi_runs))
    else:
        add(by["ethernet"], "todo", "none", "opt.st.ethernet_todo", n_wired=len(wired_runs), n_wifi=len(wifi_runs))
    # 4. time of day
    day, evening = split_runs(runs)
    if len(day) >= 3 and len(evening) >= 3:
        add(by["time_of_day"], "done", "moderate", "opt.st.tod_done", n_day=len(day), n_evening=len(evening))
    else:
        add(by["time_of_day"], "waiting", "none", "opt.st.tod_waiting", n_day=len(day), n_evening=len(evening))
    # 5. DNS
    dns_issue = _issue(runs, "dns.slower_upstream") or _issue(runs, "dns.slow_recursion")
    if dns_issue is not None:
        ev = "moderate" if dns_issue.confidence != Confidence.LOW else "weak"
        add(by["dns"], "todo", ev, "opt.st.dns_todo")
    else:
        add(by["dns"], "not_needed", "none", "opt.st.dns_not_needed")
    # 6. application traffic under load
    icmp_loss = _issue(runs, "load.loss")
    bloat = _issue(runs, "load.bufferbloat")
    if icmp_loss is not None or bloat is not None:
        add(by["app_load"], "todo", "weak", "opt.st.app_load_todo")
    else:
        add(by["app_load"], "not_needed", "none", "opt.st.app_load_not_needed")
    # 7. SQM: only when loaded latency is confirmed with at least medium confidence
    if bloat is not None and bloat.confidence != Confidence.LOW and bloat.severity >= Severity.MEDIUM:
        add(by["sqm"], "todo", "moderate", "opt.st.sqm_todo")
    else:
        add(by["sqm"], "not_needed", "none", "opt.st.sqm_not_needed")
    # 8. Wi-Fi channel: only with evidence of interference
    overlap = _issue(runs, "wifi.channel_overlap")
    snr = _median(wifi_runs, "wifi", "snr_db")
    busy = cca.median is not None and cca.median > th.ex_cca_acceptable
    if busy and cca.enough:
        add(by["channel"], "todo", "strong", "opt.st.channel_cca", cca=num(cca.median), n=len(cca.points))
    elif busy:
        add(by["channel"], "waiting", "weak", "opt.st.channel_cca_few", cca=num(cca.median), n=len(cca.points),
            need=MIN_CAPTURES)
    elif overlap is not None and overlap.confidence != Confidence.LOW and snr is not None and snr < th.snr_fair:
        add(by["channel"], "todo", "moderate", "opt.st.channel_overlap", snr=num(snr))
    else:
        known = cca.available
        add(by["channel"], "not_needed", "none" if not known else "strong" if cca.enough else "weak",
            "opt.st.channel_not_needed" if known else "opt.st.channel_no_evidence", snr=num(snr),
            cca=num(cca.median), n=len(cca.points))
    # 9. ISP evidence report
    if ratio is None:
        add(by["isp_report"], "blocked", "none", "opt.st.need_plan")
    elif ratio < th.ex_plan_good_pct:
        add(by["isp_report"], "todo", "strong" if len(runs) >= 3 else "moderate", "opt.st.isp_todo",
            dl=num(dl), plan=num(plan_dn), pct=f"{ratio:.0f}")
    else:
        add(by["isp_report"], "not_needed", "strong", "opt.st.isp_not_needed", pct=f"{ratio:.0f}")
    return out


def outcome(c: Comparison | None) -> str:
    """Map a comparison verdict to improved / degraded / no meaningful difference / insufficient data.

    A non-significant change that is still larger than the practical minimum is *insufficient
    data* (more runs could settle it), not "no difference"."""
    if c is None or c.verdict == "insufficient data":
        return "insufficient data"
    if c.verdict == "improved":
        return "improved"
    if c.verdict == "worse":
        return "degraded"
    if c.verdict == "below practical threshold":
        return "no meaningful difference"
    if c.change is not None and c.min_change is not None and abs(c.change) >= c.min_change:
        return "insufficient data"
    return "no meaningful difference"
