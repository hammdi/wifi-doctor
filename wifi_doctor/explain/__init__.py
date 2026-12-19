"""Plain-language explanations of metrics (no AI needed).

For each important metric WiFi Doctor can answer the same 14 questions: what it is, what it
measures, its unit, how it is measured, what the current value means, whether it is good /
acceptable / concerning / unknown, why it matters, the impact on everyday use, possible
causes, how confident we are, what would confirm the cause, what to do next, what *not* to
change and how to verify a change.

The texts live in the translation catalogue (``ex.<topic>.<field>``). The rating uses the
indicative levels of ``analysis.thresholds`` (configurable, documented in docs/THRESHOLDS.md):
they describe typical home use, they are not pass/fail limits. A download or upload speed is
only rated against the *user-provided* subscribed plan; without a plan the rating is "unknown".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..analysis.thresholds import Thresholds, load_thresholds
from ..core.prefs import Preferences
from ..i18n import t
from ..reporting.fmt import num

RATINGS = ("good", "acceptable", "concerning", "unknown")
FIELDS = ("what", "measures", "unit", "how", "why", "impact", "causes", "confirm", "next", "avoid", "verify")
QUESTIONS = ("what", "measures", "unit", "how", "meaning", "rating", "why", "impact", "causes", "confidence",
             "confirm", "next", "avoid", "verify")


@dataclass(frozen=True)
class Topic:
    key: str
    metric_key: str   # KeyMetric key in reporting.analytics
    unit: str
    better: str       # higher | lower | ""


TOPICS: dict[str, Topic] = {tp.key: tp for tp in [
    Topic("download", "dl_apple", "Mbps", "higher"),
    Topic("upload", "ul_apple", "Mbps", "higher"),
    Topic("short_transfer", "dl_cf", "Mbps", ""),
    Topic("rtt_inet", "rtt_inet", "ms", "lower"),
    Topic("rtt_gw", "rtt_gw", "ms", "lower"),
    Topic("jitter", "jit_inet", "ms", "lower"),
    Topic("loss", "loss_inet", "%", "lower"),
    Topic("loaded_latency", "queue_dl", "ms", "lower"),
    Topic("dns_uncached", "dns_sys_u", "ms", "lower"),
    Topic("dns_cached", "dns_sys_c", "ms", "lower"),
    Topic("rssi", "rssi", "dBm", "higher"),
    Topic("snr", "snr", "dB", "higher"),
    Topic("phy", "phy", "Mbps", "higher"),
    Topic("channel_util", "cca", "%", "lower"),
    Topic("tcp_retx", "tcp_retx", "%", "lower"),
]}
TOPIC_BY_METRIC = {tp.metric_key: tp.key for tp in TOPICS.values()}


def _bands(v: float, good: float, acceptable: float, *, higher: bool = False) -> str:
    if higher:
        return "good" if v >= good else "acceptable" if v >= acceptable else "concerning"
    return "good" if v <= good else "acceptable" if v <= acceptable else "concerning"


def _vs_plan(v: float, plan: float | None, th: Thresholds) -> str:
    if not plan:
        return "unknown"
    return _bands(100 * v / plan, th.ex_plan_good_pct, th.ex_plan_acceptable_pct, higher=True)


Rater = Callable[[float, Thresholds, Preferences, dict], str]
RATERS: dict[str, Rater] = {
    "download": lambda v, th, p, c: _vs_plan(v, p.plan_down_mbps, th),
    "upload": lambda v, th, p, c: _vs_plan(v, p.plan_up_mbps, th),
    "short_transfer": lambda v, th, p, c: "unknown",
    "rtt_inet": lambda v, th, p, c: _bands(v, th.ex_inet_rtt_good, th.inet_rtt_medium),
    "rtt_gw": lambda v, th, p, c: _bands(v, th.ex_gw_rtt_good, th.gw_rtt_medium),
    "jitter": lambda v, th, p, c: _bands(v, th.ex_jitter_good, th.inet_jitter_medium),
    "loss": lambda v, th, p, c: _bands(v, th.ex_loss_good, th.loss_medium),
    "loaded_latency": lambda v, th, p, c: _bands(v, th.bloat_low, th.bloat_medium),
    "dns_uncached": lambda v, th, p, c: _bands(v, th.ex_dns_uncached_good, th.dns_uncached_medium),
    "dns_cached": lambda v, th, p, c: _bands(v, th.ex_dns_cached_good, th.ex_dns_cached_acceptable),
    "rssi": lambda v, th, p, c: _bands(v, th.rssi_fair, th.rssi_weak, higher=True),
    "snr": lambda v, th, p, c: _bands(v, th.snr_fair, th.snr_poor, higher=True),
    "phy": lambda v, th, p, c: _rate_phy(v, th, c),
    "channel_util": lambda v, th, p, c: _bands(v, th.ex_cca_good, th.ex_cca_acceptable),
    "tcp_retx": lambda v, th, p, c: _bands(v, th.ex_tcp_retx_good, th.tcp_retransmit_medium),
}


def _rate_phy(v: float, th: Thresholds, ctx: dict) -> str:
    """The link rate is judged by whether it can carry the measured Internet speed."""
    dl = ctx.get("download")
    if not dl:
        return "unknown"
    usable = v * th.phy_efficiency
    return "good" if usable >= 1.5 * dl else "acceptable" if usable >= dl else "concerning"


@dataclass
class Explanation:
    topic: str
    title: str
    value: float | None
    unit: str
    status: str             # measured | estimated | unavailable
    rating: str             # good | acceptable | concerning | unknown
    rating_label: str
    meaning: str
    confidence: str         # high | medium | low | none
    confidence_text: str
    answers: dict[str, str] = field(default_factory=dict)  # field -> text, for FIELDS

    @property
    def value_text(self) -> str:
        return "—" if self.value is None else f"{num(self.value)} {self.unit}".strip()

    def items(self, lang: str | None = None) -> list[tuple[str, str, str]]:
        """The 14 questions as (key, question, answer), in a fixed order."""
        extra = {"meaning": self.meaning, "rating": self.rating_label, "confidence": self.confidence_text}
        return [(q, t(f"ex.q.{q}", lang), extra.get(q) or self.answers.get(q, "")) for q in QUESTIONS]

    def qa(self, lang: str | None = None) -> list[tuple[str, str]]:
        return [(q, a) for _, q, a in self.items(lang)]


def _confidence(status: str, runs: int) -> str:
    if status == "unavailable":
        return "none"
    if status == "estimated":
        return "low"
    return "high" if runs >= 3 else "medium"


def explain(topic: str, value: float | None, *, status: str = "measured", runs: int = 1,
            lang: str | None = None, thresholds: Thresholds | None = None, prefs: Preferences | None = None,
            context: dict | None = None, reason: str = "") -> Explanation:
    """Explain one metric value. ``context`` may hold other values a meaning refers to
    (download, upload, phy); ``reason`` is the (translated) reason a value is unavailable."""
    tp = TOPICS[topic]
    th = thresholds or load_thresholds()
    pr = prefs or Preferences()
    ctx = dict(context or {})
    if value is None or status == "unavailable":
        status, rating = "unavailable", "unknown"
    else:
        rating = RATERS[topic](float(value), th, pr, ctx)
    params = _params(topic, value, tp.unit, th, pr, ctx)
    if status == "unavailable":
        meaning = t("ex.meaning.unavailable", lang, reason=reason or t("reason.not_measured", lang))
    else:
        meaning = t(f"ex.{topic}.meaning.{rating}", lang, **params)
    conf = _confidence(status, runs)
    return Explanation(
        topic=topic, title=t(f"ex.{topic}.title", lang), value=value, unit=tp.unit, status=status, rating=rating,
        rating_label=t(f"rating.{rating}", lang), meaning=meaning, confidence=conf,
        confidence_text=t(f"ex.confidence.{conf}", lang, runs=runs),
        answers={f: t(f"ex.{topic}.{f}", lang, **params) for f in FIELDS})


def _params(topic: str, value: float | None, unit: str, th: Thresholds, pr: Preferences, ctx: dict) -> dict:
    v = num(value) if value is not None else "—"
    out = {"value": v, "unit": unit}
    plan = pr.plan_down_mbps if topic == "download" else pr.plan_up_mbps if topic == "upload" else None
    if plan and value is not None:
        out.update(plan=num(plan), pct=f"{100 * float(value) / plan:.0f}")
    if topic == "phy" and value is not None:
        out["usable"] = num(float(value) * th.phy_efficiency)
        out["download"] = num(ctx["download"]) if ctx.get("download") else "—"
    if topic == "short_transfer":
        out["download"] = num(ctx["download"]) if ctx.get("download") else "—"
    return out


def phy_vs_internet(phy: float | None, download: float | None, lang: str | None = None,
                    thresholds: Thresholds | None = None) -> str:
    """Why a 300 Mbps Wi-Fi link rate does not mean 300 Mbps of Internet speed."""
    th = thresholds or load_thresholds()
    if phy is None or download is None:
        return t("ex.phy_vs_internet.generic", lang)
    return t("ex.phy_vs_internet.text", lang, phy=num(phy), usable=num(phy * th.phy_efficiency),
             download=num(download), pct=f"{100 * th.phy_efficiency:.0f}")


GLOSSARY = ("latency", "rtt", "jitter", "packet_loss", "icmp", "tcp", "tcp_retx", "throughput", "sustained",
            "burst", "bufferbloat", "sqm", "qos", "dns", "resolver", "dns_cache", "rssi", "noise", "snr",
            "phy", "mcs", "band", "channel", "channel_width", "channel_util", "dfs", "gateway", "isp", "arp",
            "median", "p95", "significance", "holm")


def glossary(lang: str | None = None) -> list[tuple[str, str, str]]:
    """(key, term, definition), sorted by the term in the selected language."""
    rows = [(k, t(f"gl.{k}.term", lang), t(f"gl.{k}.def", lang)) for k in GLOSSARY]
    return sorted(rows, key=lambda r: r[1].casefold())
