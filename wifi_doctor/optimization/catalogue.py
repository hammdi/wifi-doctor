"""Optimisation catalogue: every lever worth knowing about, with what the evidence says today.

Where the guided plan (``plan.py``) is an ordered path, the catalogue is the complete map:
radio, Internet throughput, latency & gaming, DNS, devices & traffic. Plan steps are reused,
not duplicated. A verdict always follows from stored measurements:

    act            evidence supports a change the user can make (or ask the ISP for)
    measure        a measurement is missing; nothing should be changed yet
    ok             measured and healthy: nothing to gain here
    not_supported  possible in theory, but the evidence does not support it now
    no_source      cannot be measured reliably by this app; never estimated or invented

Ranking is a plain sort: verdict, then evidence strength, then practical impact, then risk.
There is deliberately no numeric score.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..analysis.cca import MIN_CAPTURES, NOT_IMPORTED, CcaState
from ..analysis.thresholds import Thresholds, load_thresholds
from ..core import stats
from ..core.models import RunResult
from ..core.prefs import Preferences
from ..i18n import t
from ..reporting.fmt import num
from .plan import PlanStep, _median, build_plan

CATEGORIES = ("radio", "throughput", "latency", "dns", "devices")
VERDICTS = ("act", "measure", "ok", "not_supported", "no_source")
EVIDENCE = ("strong", "moderate", "weak", "none")
LEVELS = ("high", "medium", "low", "unknown")
RISKS = ("none", "low", "medium", "high")
TEXT_FIELDS = ("title", "hypothesis", "prereq", "steps", "rollback", "verify", "benefit")


@dataclass(frozen=True)
class Lever:
    key: str
    category: str
    benefit: str = "low"
    risk: str = "none"
    cost: str = "none"
    difficulty: str = "easy"
    actor: str = "you"
    equipment: str = "none"      # none | adapter | router_admin | router_sqm
    changes: bool = False        # False: a measurement or a check, nothing to undo
    from_plan: bool = False      # texts, status and spec come from the plan step of the same key


LEVERS: tuple[Lever, ...] = (
    Lever("band", "radio", "high", "low", equipment="none", changes=True),
    Lever("signal", "radio", "medium", "none", changes=True),
    Lever("channel_use", "radio", "medium"),
    Lever("channel", "radio", equipment="router_admin", changes=True, from_plan=True),
    Lever("width", "radio", "low", "medium", difficulty="moderate", equipment="router_admin", changes=True),
    Lever("link_rate", "radio", "low"),
    Lever("plan_compare", "throughput", from_plan=True),
    Lever("ethernet", "throughput", equipment="adapter", from_plan=True),
    Lever("time_of_day", "throughput", from_plan=True),
    Lever("burst", "throughput", "low"),
    Lever("destinations", "throughput", "medium"),
    Lever("isp_report", "throughput", from_plan=True),
    Lever("idle", "latency", "medium"),
    Lever("app_load", "latency", from_plan=True),
    Lever("sqm", "latency", equipment="router_sqm", changes=True, from_plan=True),
    Lever("retransmissions", "latency", "medium"),
    Lever("game_server", "latency", "medium"),
    Lever("dns", "dns", changes=True, from_plan=True),
    Lever("dns_reliability", "dns", "medium"),
    Lever("device_presence", "devices", "low"),
    Lever("device_band", "devices", "low", equipment="router_admin"),
    Lever("device_traffic", "devices", "medium", equipment="router_admin"),
)


@dataclass
class Entry:
    lever: Lever
    verdict: str
    evidence: str
    why_key: str
    params: dict[str, Any] = field(default_factory=dict)
    step: PlanStep | None = None

    def _spec(self, name: str) -> str:
        return getattr(self.step.spec if self.step else self.lever, name)

    benefit = property(lambda self: self._spec("benefit"))
    risk = property(lambda self: self._spec("risk"))
    cost = property(lambda self: self._spec("cost"))
    difficulty = property(lambda self: self._spec("difficulty"))
    actor = property(lambda self: self._spec("actor"))

    def text(self, fld: str, lang: str | None = None) -> str:
        if self.step is not None:
            return self.step.text(fld, lang)
        if fld == "rollback" and not self.lever.changes:
            return t("cat.rollback_none", lang)
        if fld == "prereq" and self.lever.equipment == "none":
            return t("cat.prereq_none", lang)
        return t(f"cat.{self.lever.key}.{fld}", lang, **self.params)

    def why(self, lang: str | None = None) -> str:
        return t(self.why_key, lang, **self.params)


_PLAN_VERDICT = {"todo": "measure", "waiting": "measure", "blocked": "measure", "done": "ok",
                 "not_needed": "not_supported"}


def _values(runs: list[RunResult], module: str, metric: str) -> list[float]:
    return [float(v) for r in runs if (m := r.module(module)) and isinstance(v := m.value(metric), (int, float))]


def build_catalogue(runs: list[RunResult], prefs: Preferences, plan: list[PlanStep] | None = None,
                    cca: CcaState = NOT_IMPORTED, thresholds: Thresholds | None = None) -> list[Entry]:
    """Ranked catalogue for the given runs; nothing in it is assumed."""
    th = thresholds or load_thresholds()
    runs = [r for r in runs if set(r.modules) != {"wifi_privileged"}]
    steps = {s.spec.key: s for s in (plan if plan is not None else build_plan(runs, prefs, th, cca))}
    wifi = [r for r in runs if r.context.is_wifi]
    strength = "strong" if len(runs) >= 3 else "moderate" if runs else "none"
    out: list[Entry] = []
    for lever in LEVERS:
        if lever.from_plan:
            step = steps[lever.key]
            verdict = _PLAN_VERDICT[step.status]
            if step.status == "todo" and (lever.changes or lever.key == "isp_report"):
                verdict = "act"
            if lever.key == "plan_compare" and step.status == "done" and step.status_key == "opt.st.plan_below":
                verdict = "measure"
            out.append(Entry(lever, verdict, step.evidence, step.status_key, step.params, step))
            continue
        verdict, ev, variant, params = _evaluate(lever.key, runs, wifi, th, cca, strength)
        out.append(Entry(lever, verdict, ev, f"cat.{lever.key}.st.{variant}", params))
    return rank(out)


def rank(entries: list[Entry]) -> list[Entry]:
    order = {e.lever.key: i for i, e in enumerate(entries)}
    return sorted(entries, key=lambda e: (VERDICTS.index(e.verdict), EVIDENCE.index(e.evidence),
                                          LEVELS.index(e.benefit), RISKS.index(e.risk), order[e.lever.key]))


Result = tuple[str, str, str, dict[str, Any]]  # verdict, evidence, text variant, params


def _evaluate(key: str, runs: list[RunResult], wifi: list[RunResult], th: Thresholds, cca: CcaState,
              strength: str) -> Result:
    missing: Result = ("measure", "none", "missing", {})
    last = wifi[-1].module("wifi") if wifi else None
    phy, dl = _values(wifi, "wifi", "tx_rate_mbps"), _values(wifi, "speed", "download_mbps")
    if key == "band":
        m = last.get("band") if last else None
        if m is None or not m.available:
            return missing
        on5 = not str(m.value).startswith("2")
        return ("ok" if on5 else "act", strength, "ok" if on5 else "act", {"band": str(m.value)})
    if key == "signal":
        rssi, snr = _median(wifi, "wifi", "rssi_dbm"), _median(wifi, "wifi", "snr_db")
        if rssi is None or snr is None:
            return missing
        good = rssi >= th.rssi_fair and snr >= th.snr_fair
        return "ok" if good else "act", strength, "ok" if good else "act", {"rssi": num(rssi), "snr": num(snr)}
    if key == "channel_use":
        if not cca.available:
            return "measure", "none", cca.state, {}
        p = {"cca": num(cca.median), "n": len(cca.points), "need": MIN_CAPTURES}
        if not cca.enough:
            return "measure", "weak", "few", p
        busy = (cca.median or 0) > th.ex_cca_acceptable
        return "measure" if busy else "ok", "strong", "busy" if busy else "ok", p
    if key == "width":
        width = last.value("channel_width_mhz") if last else None
        if width is None:
            return missing
        p = {"width": num(width), "cca": num(cca.median)}
        if cca.enough and (cca.median or 0) > th.ex_cca_acceptable and width > 40:
            return "act", "moderate", "act", p
        return "not_supported", "none" if not cca.available else "moderate", "no_evidence", p
    if key == "link_rate":
        if not phy or not dl:
            return missing
        lo, hi = min(phy), max(phy)
        med = stats.median(dl) or 0.0
        p = {"phy": num(stats.median(phy)), "usable": num((stats.median(phy) or 0) * th.phy_efficiency),
             "dl": num(med), "lo": num(lo), "hi": num(hi)}
        carries = lo * th.phy_efficiency >= 1.5 * med
        if hi >= 1.5 * lo:  # natural experiment: did the download follow the link rate?
            at_hi = stats.median([v for r in wifi if _values([r], "wifi", "tx_rate_mbps") == [hi]
                                  for v in _values([r], "speed", "download_mbps")])
            if carries and at_hi is not None and at_hi <= 1.15 * med:
                return "ok", strength, "varied", {**p, "dl_hi": num(at_hi)}
        return "ok" if carries else "measure", strength, "ok" if carries else "low", p
    if key == "burst":
        short = _median(runs, "speed", "cf_single_stream_mbps")
        steady = _median(runs, "speed", "download_mbps")
        if short is None or steady is None:
            return missing
        return "ok", "moderate", "ok" if short > 1.15 * steady else "same", {"short": num(short), "dl": num(steady)}
    if key == "destinations":
        return "measure", "none", "one", {"dl": num(_median(runs, "speed", "download_mbps"))}
    if key == "idle":
        rtt, jit = _median(runs, "latency", "rtt_median_ms", "1.1.1.1"), _median(runs, "latency", "jitter_ms", "1.1.1.1")
        loss = [float(v) for r in runs if (lat := r.module("latency"))
                and isinstance(v := lat.value("loss_pct", "1.1.1.1"), (int, float))]
        if rtt is None or jit is None or not loss:
            return missing
        bad = sum(x >= th.loss_medium for x in loss)
        p = {"rtt": num(rtt), "jitter": num(jit), "bad": bad, "n": len(loss),
             "worst": num(max(loss))}
        if rtt > th.inet_rtt_medium or jit > th.inet_jitter_medium or 2 * bad >= len(loss):
            return "measure", strength, "high", p
        return "ok", strength, "ok_once" if bad else "ok", p
    if key == "retransmissions":
        v = _median(runs, "interface", "tcp_retransmit_pct")
        if v is None:
            return "no_source", "none", "none", {}
        normal = v <= th.tcp_retransmit_medium
        return "ok" if normal else "measure", strength, "ok" if normal else "high", {"v": num(v)}
    if key == "dns_reliability":
        fails = [float(m.numeric) for r in runs if (mod := r.module("dns")) and r.context.dns_servers
                 for m in mod.measurements if m.metric == "dns_failure_pct" and m.target == r.context.dns_servers[0]
                 and m.available and m.numeric is not None]
        if not fails:
            return missing
        fail = stats.median(fails) or 0.0
        return ("ok" if fail == 0 else "measure", strength, "ok" if fail == 0 else "high",
                {"fail": num(fail), "n": len(fails)})
    if key == "device_presence":
        mod = next((d for r in reversed(runs) if (d := r.module("devices")) and d.value("devices_total") is not None),
                   None)
        if mod is None:
            return missing
        return "ok", "moderate", "ok", {"total": num(mod.value("devices_total")), "answered": num(mod.value("devices_icmp")),
                                        "cached": num(mod.value("devices_silent_to_ping"))}
    return "no_source", "none", "none", {}  # game_server, device_band, device_traffic
