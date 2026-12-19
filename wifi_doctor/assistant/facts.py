"""The assistant's only source of truth: a fact sheet built from stored measurements.

Every fact has an identifier the answers cite (``[M3]`` measurement, ``[F2]`` finding,
``[U1]`` user-provided, ``[X4]`` unavailable) and an evidence label (MEASURED, ESTIMATED,
USER-PROVIDED, UNAVAILABLE for values; CONFIRMED, SUSPECTED, UNDER REVIEW for findings).

Privacy: the fact sheet never contains the network name (SSID), MAC addresses, BSSIDs,
device addresses or names; only public resolver addresses (e.g. 1.1.1.1) and the
anonymous role of each target ("router", "Internet") appear.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..core.privacy import MAC_RE
from ..explain import TOPIC_BY_METRIC, explain
from ..i18n import t
from ..i18n.tech import reason_text
from ..reporting.analytics import KEY_METRICS, ReportData
from ..reporting.fmt import num

LABEL = {"measured": "MEASURED", "estimated": "ESTIMATED", "imported": "IMPORTED", "unavailable": "UNAVAILABLE",
         "user-provided": "USER-PROVIDED", "confirmed": "CONFIRMED", "suspected": "SUSPECTED",
         "under_review": "UNDER REVIEW"}
EVKEY = {v: k.replace("-", "_") for k, v in LABEL.items()}  # "USER-PROVIDED" -> "user_provided"


@dataclass
class Fact:
    id: str
    key: str            # metric key / issue code / pref name
    label: str          # localised name
    value: str          # localised value text (with unit)
    evidence: str       # MEASURED | ESTIMATED | USER-PROVIDED | UNAVAILABLE | CONFIRMED | SUSPECTED | UNDER REVIEW
    detail: str = ""    # rating / confidence / reason, localised
    number: float | None = None

    def evidence_text(self, lang: str | None = None) -> str:
        return t(f"evlabel.{EVKEY.get(self.evidence, 'unavailable')}", lang)

    def line(self, lang: str | None = None) -> str:
        extra = f" — {self.detail}" if self.detail else ""
        return f"[{self.id}] {self.label}: {self.value} ({self.evidence_text(lang)}){extra}"


@dataclass
class FactSheet:
    lang: str
    runs: list[int]
    period: str
    facts: list[Fact] = field(default_factory=list)
    data: ReportData | None = None

    def by_key(self, key: str) -> Fact | None:
        return next((f for f in self.facts if f.key == key), None)

    def of(self, prefix: str) -> list[Fact]:
        return [f for f in self.facts if f.id.startswith(prefix)]

    def text(self) -> str:
        head = t("as.sheet.head", self.lang, runs=len(self.runs), period=self.period)
        return "\n".join([head, *[f.line(self.lang) for f in self.facts]])

    def to_json(self) -> str:
        return json.dumps([f.__dict__ for f in self.facts], ensure_ascii=False)


def _safe(text: str) -> str:
    return MAC_RE.sub("[MAC]", text)


def build_facts(d: ReportData) -> FactSheet:
    lang = d.lang
    a, b = d.period_start.astimezone(), d.period_end.astimezone()
    sheet = FactSheet(lang, [r.run_id or 0 for r in d.runs], f"{a:%Y-%m-%d %H:%M} → {b:%Y-%m-%d %H:%M}", data=d)
    n = 0
    dl = d.metrics["dl_apple"].median
    for km in KEY_METRICS:
        m = d.metrics[km.key]
        if not m.values:
            continue
        n += 1
        detail = t("as.fact.runs", lang, n=len(m.values), lo=num(m.minimum), hi=num(m.maximum))
        topic = TOPIC_BY_METRIC.get(km.key)
        if topic:
            e = explain(topic, m.median, status=m.status, runs=len(m.values), lang=lang, prefs=d.prefs,
                        context={"download": dl})
            detail += " · " + t("as.fact.rating", lang, rating=e.rating_label)
        sheet.facts.append(Fact(f"M{n}", km.key, km.label(lang), f"{num(m.median)} {km.unit}", LABEL[m.status],
                                detail, m.median))
    n = 0
    for s in d.issues:
        n += 1
        sheet.facts.append(Fact(f"F{n}", s.issue.code, s.issue_title(lang), t(f"sev.{int(s.issue.severity)}", lang),
                                LABEL[s.state], t("as.fact.finding", lang, conf=t(f"conf.{s.issue.confidence}", lang),
                                                   seen=s.runs_with, total=s.runs_total,
                                                   cause=s.issue_text("cause", lang))))
    n = 0
    pr = d.prefs
    for key, val, unit in (("plan_down_mbps", pr.plan_down_mbps, "Mbps"), ("plan_up_mbps", pr.plan_up_mbps, "Mbps"),
                           ("router_model", pr.router_model, ""), ("connection_type", pr.connection_type, "")):
        n += 1
        if val:
            detail = pr.router_model_source if key == "router_model" and pr.router_model_source else ""
            sheet.facts.append(Fact(f"U{n}", key, t(f"pref.{key}", lang), f"{num(val) if unit else val} {unit}".strip(),
                                    LABEL["user-provided"], _safe(detail), val if unit else None))
        else:
            sheet.facts.append(Fact(f"U{n}", key, t(f"pref.{key}", lang), t("as.fact.not_provided", lang),
                                    LABEL["unavailable"]))
    n = 0
    for module, metric, reason in d.unavailable:
        n += 1
        sheet.facts.append(Fact(f"X{n}", f"{module}.{metric}", t(f"m.{module}.{metric}", lang),
                                t("word.unavailable", lang), LABEL["unavailable"], reason_text(reason, lang)))
    n = 0
    if d.tod is not None:
        for r in d.tod.rows:
            if r.spec.key in ("dl_apple", "ul_apple", "rtt_inet", "loss_inet_dl"):
                n += 1
                sheet.facts.append(Fact(
                    f"T{n}", f"tod.{r.spec.key}", t("as.fact.tod", lang, metric=t(f"km.{r.spec.key}", lang)),
                    t("as.fact.tod_value", lang, day=num(r.day_median), evening=num(r.evening_median),
                      unit=r.spec.unit, nd=len(r.day), ne=len(r.evening)),
                    LABEL["measured"], t(f"tod.verdict.{r.verdict.replace(' ', '_')}", lang,
                                          direction=t(f"tod.dir.{r.direction}", lang))))
    return sheet
