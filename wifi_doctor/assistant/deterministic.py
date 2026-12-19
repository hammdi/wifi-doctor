"""Deterministic answers: intent detection by keywords (FR/EN/AR) + templates filled with facts.

Works without any AI model. Every statement is built from the fact sheet and cites the fact
it rests on; hypotheses are labelled as such, unknowns are stated, nothing is invented (no
plan speed, ISP configuration or router capability that the user did not provide).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from ..i18n import t
from ..reporting.fmt import num
from .facts import Fact, FactSheet

INTENTS: dict[str, tuple[str, ...]] = {
    "dns_speed": ("dns", "+speed", "+vitesse", "+debit", "+download", "+telechargement", "+سرعة", "+التنزيل"),
    "dns_router": ("dns", "+router", "+routeur", "+box", "+slower", "+lent", "+موجه", "+الراوتر", "+أبطأ"),
    "buy_router": ("buy", "purchase", "acheter", "achat", "nouveau routeur", "new router", "another router",
                   "autre routeur", "شراء", "أشتري", "جهاز توجيه آخر", "راوتر جديد"),
    "phy": ("300", "phy", "link rate", "debit de liaison", "vitesse de liaison", "معدل الربط", "سرعة الربط"),
    "rssi": ("rssi", "dbm", "-57", "signal", "إشارة", "الإشارة", "snr"),
    "loss": ("loss", "lost", "perte", "perdu", "perdus", "fuite", "فقدان", "مفقودة", "تضيع", "packet", "paquet"),
    "confirmed": ("confirmed", "hypothesis", "confirme", "hypothese", "certain", "مؤكد", "مؤكدة", "فرضية"),
    "test_first": ("test first", "first", "d'abord", "en premier", "commencer", "start", "أولا", "أولاً", "أبدأ",
                   "البداية"),
    "verify": ("verify", "prove", "check that", "verifier", "prouver", "ameliore", "improved", "تحقق", "أتحقق",
               "تحسن", "أثبت"),
    "compare": ("compare", "evening", "soir", "soiree", "night", "jour", "daytime", "مساء", "المساء", "مقارنة",
                "النهار"),
    "safe_test": ("safe test", "guide me", "guide", "test sur", "experience", "experiment", "اختبار آمن",
                  "أرشدني", "تجربة"),
    "wifi_bottleneck": ("canal", "channel", "congest", "encombr", "cca", "قناة", "القناة", "ازدحام", "bottleneck", "goulot", "goulet", "limite", "wi-fi the", "le wi-fi", "wifi", "واي فاي",
                        "عنق الزجاجة", "الواي فاي"),
    "latency": ("latency", "ping", "jitter", "lag", "latence", "gigue", "زمن", "التأخير", "تأخير"),
    "report": ("report", "rapport", "explain", "explique", "summary", "resume", "situation", "تقرير", "اشرح",
               "ملخص", "الوضع"),
    "speed": ("download", "speed", "47", "mbps", "slow", "vitesse", "debit", "lent", "telechargement",
              "سرعة", "التنزيل", "بطيء", "ميغابت"),
}
ORDER = list(INTENTS)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c) or "؀" <= c <= "ۿ")


def detect_intent(question: str) -> str:
    """Highest keyword score wins (ties: the more specific intent, i.e. earlier in ORDER).
    Keywords starting with '+' only count when another keyword of the intent matched."""
    q = _norm(question)
    best, score = "overview", 0
    for intent in ORDER:
        words = INTENTS[intent]
        base = sum(1 for w in words if not w.startswith("+") and _norm(w) in q)
        if not base:
            continue
        bonus = sum(1 for w in words if w.startswith("+") and _norm(w[1:]) in q)
        required_bonus = any(w.startswith("+") for w in words)
        if required_bonus and not bonus:
            continue
        s = base + bonus
        if s > score:
            best, score = intent, s
    return best


@dataclass
class Answer:
    intent: str
    sections: list[tuple[str, list[str]]] = field(default_factory=list)  # (heading key, lines)
    cited: list[str] = field(default_factory=list)
    backend: str = "deterministic"
    text: str = ""             # final markdown
    warning: str = ""

    def markdown(self, lang: str) -> str:
        if self.text:
            return self.text
        out = []
        for head, lines in self.sections:
            if not lines:
                continue
            out.append(f"**{t(head, lang)}**")
            out += [f"- {ln}" for ln in lines]
        return "\n".join(out)


class _Ctx:
    def __init__(self, sheet: FactSheet):
        self.s = sheet
        self.lang = sheet.lang
        self.cited: list[str] = []

    def f(self, key: str) -> Fact | None:
        return self.s.by_key(key)

    def c(self, fact: Fact | None) -> str:
        if fact is None:
            return ""
        if fact.id not in self.cited:
            self.cited.append(fact.id)
        return f"[{fact.id}]"

    def t(self, key: str, **kw) -> str:
        return t(key, self.lang, **kw)

    def value(self, key: str) -> str:
        f = self.f(key)
        return f"{f.value} {self.c(f)}" if f else self.t("as.missing_value")

    def finding(self, prefix: str) -> Fact | None:
        return next((f for f in self.s.of("F") if f.key.startswith(prefix)), None)

    def finding_line(self, prefix: str) -> str | None:
        f = self.finding(prefix)
        if f is None:
            return None
        return self.t("as.finding_line", title=f.label, state=self.t(f"evlabel.{_state_key(f.evidence)}"),
                      ref=self.c(f))

    def plan(self) -> Fact | None:
        f = self.f("plan_down_mbps")
        return f if f and f.evidence == "USER-PROVIDED" else None


def _state_key(evidence: str) -> str:
    return {"CONFIRMED": "confirmed", "SUSPECTED": "suspected", "UNDER REVIEW": "under_review",
            "MEASURED": "measured", "ESTIMATED": "estimated", "USER-PROVIDED": "user_provided"}.get(evidence,
                                                                                                    "unavailable")


def _speed(x: _Ctx) -> list[tuple[str, list[str]]]:
    facts, hyp, unk, nxt = [], [], [], []
    dl, ul, cf, phy = x.f("dl_apple"), x.f("ul_apple"), x.f("dl_cf"), x.f("phy")
    if dl:
        facts.append(x.t("as.speed.dl", v=dl.value, detail=dl.detail, ref=x.c(dl)))
    if ul:
        facts.append(x.t("as.speed.ul", v=ul.value, ref=x.c(ul)))
    if cf:
        facts.append(x.t("as.speed.short", v=cf.value, ref=x.c(cf)))
    if phy and dl:
        facts.append(x.t("as.speed.phy", phy=phy.value, ref=x.c(phy)))
    plan = x.plan()
    if plan and dl and dl.number and plan.number:
        facts.append(x.t("as.speed.vs_plan", plan=plan.value, pct=f"{100 * dl.number / plan.number:.0f}",
                         ref=x.c(plan)))
    for line in (x.finding_line("isp.throughput_ceiling"), x.finding_line("isp.short_transfer_burst")):
        if line:
            hyp.append(line)
    if phy and dl:
        hyp.append(x.t("as.speed.wifi_not_limit"))
    if not plan:
        unk.append(x.t("as.unknown.plan"))
    unk.append(x.t("as.unknown.ethernet"))
    nxt += [x.t("as.next.plan") if not plan else x.t("as.next.isp_if_below"), x.t("as.next.ethernet")]
    return [("as.h.facts", facts), ("as.h.hypotheses", hyp), ("as.h.unknown", unk), ("as.h.next", nxt)]


def _wifi_bottleneck(x: _Ctx):
    facts, hyp, unk = [], [], []
    for key in ("rssi", "snr", "phy", "rtt_gw", "loss_gw"):
        f = x.f(key)
        if f:
            facts.append(f"{f.label}: {f.value} — {f.detail} {x.c(f)}")
    dl = x.f("dl_apple")
    if dl:
        facts.append(f"{dl.label}: {dl.value} {x.c(dl)}")
    w = x.finding("wifi.")
    if w:
        hyp.append(x.finding_line(w.key) or "")
    else:
        hyp.append(x.t("as.wifi.no_finding"))
    hyp.append(x.t("as.wifi.reasoning"))
    cca = x.f("cca")
    if cca:
        facts.append(f"{cca.label}: {cca.value} — {cca.detail} {x.c(cca)}")
    else:
        unk.append(x.t("as.unknown.cca"))
    unk.append(x.t("as.unknown.ethernet"))
    return [("as.h.facts", facts), ("as.h.hypotheses", hyp), ("as.h.unknown", unk),
            ("as.h.next", [x.t("as.next.ethernet")])]


def _rssi(x: _Ctx):
    facts = []
    for key in ("rssi", "snr", "noise"):
        f = x.f(key)
        if f:
            facts.append(f"{f.label}: {f.value} — {f.detail} {x.c(f)}")
    return [("as.h.facts", facts), ("as.h.meaning", [x.t("as.rssi.explain")]),
            ("as.h.next", [x.t("as.rssi.next")]), ("as.h.avoid", [x.t("as.rssi.avoid")])]


def _dns_router(x: _Ctx):
    facts = []
    d = x.s.data
    if d is not None:
        for r in d.dns:
            if r["uncached_ms"] is not None:
                facts.append(x.t("as.dns.resolver", resolver=r["resolver"], unc=num(r["uncached_ms"]),
                                 cached=num(r["cached_ms"]), system=x.t("word.system") if r["system"] else ""))
    f = x.f("dns_sys_u")
    if f:
        facts.append(f"{f.label}: {f.value} {x.c(f)}")
    hyp = [ln for ln in (x.finding_line("dns."),) if ln] or [x.t("as.dns.no_finding")]
    hyp.append(x.t("as.dns.why_router"))
    return [("as.h.facts", facts), ("as.h.hypotheses", hyp), ("as.h.next", [x.t("as.dns.next")]),
            ("as.h.avoid", [x.t("as.dns.avoid")])]


def _dns_speed(x: _Ctx):
    f = x.f("dns_sys_u")
    facts = [f"{f.label}: {f.value} {x.c(f)}"] if f else []
    return [("as.h.facts", facts), ("as.h.meaning", [x.t("as.dns_speed.explain")]),
            ("as.h.next", [x.t("as.dns.next")])]


def _loss(x: _Ctx):
    facts, hyp, unk = [], [], []
    for key in ("loss_inet", "loss_inet_dl", "loss_inet_ul", "loss_gw", "tcp_retx"):
        f = x.f(key)
        if f:
            facts.append(f"{f.label}: {f.value} ({f.evidence_text(x.lang)}) {x.c(f)}")
    tcp = x.f("interface.tcp_retransmit_pct")
    if tcp:
        unk.append(f"{tcp.label}: {tcp.detail} {x.c(tcp)}")
    for line in (x.finding_line("load.loss"), x.finding_line("internet.packet_loss")):
        if line:
            hyp.append(line)
    hyp.append(x.t("as.loss.icmp_only"))
    unk.append(x.t("as.loss.unknown_app"))
    return [("as.h.facts", facts), ("as.h.hypotheses", hyp), ("as.h.unknown", unk),
            ("as.h.next", [x.t("as.loss.next")])]


def _confirmed(x: _Ctx):
    conf = [f"{f.label} {x.c(f)}" for f in x.s.of("F") if f.evidence == "CONFIRMED"]
    sus = [f"{f.label} {x.c(f)}" for f in x.s.of("F") if f.evidence == "SUSPECTED"]
    rev = [f"{f.label} {x.c(f)}" for f in x.s.of("F") if f.evidence == "UNDER REVIEW"]
    return [("as.h.confirmed", conf or [x.t("common.none")]), ("as.h.suspected", sus or [x.t("common.none")]),
            ("as.h.review", rev), ("as.h.meaning", [x.t("as.confirmed.rule")])]


def _test_first(x: _Ctx):
    d = x.s.data
    lines = []
    if d is not None:
        for step in d.plan:
            if step.status in ("todo", "waiting"):
                lines.append(x.t("as.plan_line", n=step.order, title=step.text("title", x.lang),
                                 status=step.status_text(x.lang)))
    return [("as.h.next", lines[:4] or [x.t("as.test_first.none")]), ("as.h.meaning", [x.t("as.test_first.why")])]


def _verify(x: _Ctx):
    return [("as.h.next", [x.t("as.verify.steps")]), ("as.h.meaning", [x.t("as.verify.stats")])]


def _buy_router(x: _Ctx):
    hyp = [x.t("as.buy.no_evidence")]
    b = x.finding("load.bufferbloat")
    if b is not None:
        hyp.append(x.finding_line("load.bufferbloat") or "")
    return [("as.h.meaning", hyp), ("as.h.next", [x.t("as.buy.first")]), ("as.h.avoid", [x.t("as.buy.avoid")])]


def _compare(x: _Ctx):
    tods = x.s.of("T")
    if not tods:
        return [("as.h.unknown", [x.t("as.compare.none")]), ("as.h.next", [x.t("as.compare.next")])]
    return [("as.h.facts", [f"{f.label}: {f.value} — {f.detail} {x.c(f)}" for f in tods]),
            ("as.h.meaning", [x.t("as.compare.small_sample")])]


def _safe_test(x: _Ctx):
    return [("as.h.next", [x.t("as.safe.steps")]), ("as.h.avoid", [x.t("as.safe.avoid")])]


def _phy(x: _Ctx):
    phy, dl = x.f("phy"), x.f("dl_apple")
    facts = [f"{f.label}: {f.value} {x.c(f)}" for f in (phy, dl) if f]
    from ..explain import phy_vs_internet
    text = phy_vs_internet(phy.number if phy else None, dl.number if dl else None, x.lang)
    return [("as.h.facts", facts), ("as.h.meaning", [text])]


def _latency(x: _Ctx):
    facts = []
    for key in ("rtt_gw", "rtt_inet", "jit_inet", "rtt_inet_dl", "queue_dl"):
        f = x.f(key)
        if f:
            facts.append(f"{f.label}: {f.value} — {f.detail} {x.c(f)}")
    hyp = [ln for ln in (x.finding_line("load.bufferbloat"), x.finding_line("load.inflow_latency")) if ln]
    return [("as.h.facts", facts), ("as.h.hypotheses", hyp), ("as.h.meaning", [x.t("as.latency.explain")])]


def _report(x: _Ctx):
    d = x.s.data
    lines = []
    if d is not None:
        lines.append(x.t("as.report.health", health=d.health.text("title", x.lang), confirmed=len(d.confirmed),
                         suspected=len(d.suspected)))
    out = _speed(x)[:1] + [("as.h.summary", lines)]
    conf = _confirmed(x)
    return out + conf[:2] + [("as.h.next", _test_first(x)[0][1][:3])]


def _overview(x: _Ctx):
    return _report(x) + [("as.h.examples", [x.t(f"as.example.{i}") for i in range(1, 6)])]


HANDLERS = {"speed": _speed, "wifi_bottleneck": _wifi_bottleneck, "rssi": _rssi, "dns_router": _dns_router,
            "dns_speed": _dns_speed, "loss": _loss, "confirmed": _confirmed, "test_first": _test_first,
            "verify": _verify, "buy_router": _buy_router, "compare": _compare, "safe_test": _safe_test,
            "phy": _phy, "latency": _latency, "report": _report, "overview": _overview}


def answer(question: str, sheet: FactSheet, intent: str | None = None) -> Answer:
    intent = intent or detect_intent(question)
    x = _Ctx(sheet)
    sections = HANDLERS[intent](x)
    sections = [(h, [ln for ln in lines if ln]) for h, lines in sections]
    return Answer(intent, sections, x.cited)


CITATION = re.compile(r"\[([MFUXT]\d+)\]")
