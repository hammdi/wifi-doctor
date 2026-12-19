"""Analytical PDF report (ReportLab). Independent of Streamlit: input is ``ReportData``.

Layout: cover page, then numbered sections with running header and footer ("page X of Y"),
in French, English or Arabic (right-to-left). Always a white, printable page whatever the
dashboard theme is. Every string passes through a privacy filter (MAC addresses, own SSID
unless requested), and the PDF metadata contain no user, path or network identifiers.
Output is reproducible: the same data, language and generation time give identical bytes.

All texts use a small markup shared by both directions: ``**bold**``, ```code``` and
``{{#rrggbb|text}}`` (coloured run). Left-to-right languages are rendered with ReportLab
paragraphs, Arabic with ``reporting.rtl``.
"""

from __future__ import annotations

import io
import os
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape

import matplotlib
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, HRFlowable, Image, KeepTogether,
                                NextPageTemplate, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)

from .. import __version__
from ..analysis.thresholds import load_thresholds
from ..core.palette import STATUS, TOKENS
from ..core.privacy import MAC_RE
from ..explain import TOPICS, explain, glossary, phy_vs_internet
from ..i18n import Translator, strip_isolates
from ..i18n.tech import reason_text
from ..optimization.plan import outcome
from . import pdf_charts as charts
from .analytics import KEY_METRICS, ReportData, area_counts, area_name
from .fmt import num
from .rtl import RtlParagraph, visual

T = TOKENS["light"]
S = STATUS["light"]
INK, MUTED, ACCENT, RULE = (colors.HexColor(T[k]) for k in ("text", "muted", "accent", "border"))
TINT = colors.HexColor("#f3f6fa")
ZEBRA = colors.HexColor("#f8fafc")
HEAD_BG = colors.HexColor("#e9eef5")
PAGE_W, PAGE_H = A4
MARGIN_X = 19 * mm
FRAME_W = PAGE_W - 2 * MARGIN_X

STATUS_COLOR = {"measured": S["good"], "estimated": S["warning"], "unavailable": S["neutral"], "imported": S["info"],
                "user-provided": S["info"]}
VERDICT_COLOR = {"act": S["warning"], "measure": S["info"], "ok": S["good"], "not_supported": S["neutral"],
                 "no_source": S["neutral"]}
STATE_COLOR = {"confirmed": S["critical"], "suspected": S["warning"], "under_review": S["neutral"]}
HEALTH_COLOR = {"good": S["good"], "good_unconfirmed": S["good"], "fair": S["warning"], "poor": S["critical"],
                "unknown": S["neutral"]}
SEV_COLOR = {4: S["critical"], 3: S["serious"], 2: S["warning"], 1: S["info"], 0: S["neutral"]}
AREA_COLOR = {"ok": S["good"], "watch": S["info"], "problem": S["warning"]}
RISK_COLOR = {"none": S["good"], "low": S["good"], "medium": S["warning"], "high": S["critical"],
              "unknown": S["neutral"]}
RATING_COLOR = {"good": S["good"], "acceptable": S["info"], "concerning": S["warning"], "unknown": S["neutral"]}
OUTCOME_KEY = {"improved": "verdict.improved", "degraded": "verdict.degraded",
               "no meaningful difference": "verdict.no_difference", "insufficient data": "verdict.insufficient"}


# --- fonts & styles ------------------------------------------------------------------------

_FONTS_READY = False


def _fonts() -> None:
    global _FONTS_READY
    if _FONTS_READY:
        return
    d = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    for name, file in (("WD", "DejaVuSans.ttf"), ("WD-Bold", "DejaVuSans-Bold.ttf"),
                       ("WD-Italic", "DejaVuSans-Oblique.ttf"), ("WD-BoldItalic", "DejaVuSans-BoldOblique.ttf"),
                       ("WD-Mono", "DejaVuSansMono.ttf")):
        pdfmetrics.registerFont(TTFont(name, os.path.join(d, file)))
    pdfmetrics.registerFontFamily("WD", normal="WD", bold="WD-Bold", italic="WD-Italic", boldItalic="WD-BoldItalic")
    _FONTS_READY = True


def _styles(rtl: bool) -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("body", fontName="WD", fontSize=8.8, leading=12.6 if not rtl else 13.4, textColor=INK,
                          spaceAfter=4, alignment=TA_RIGHT if rtl else 0)
    return {
        "body": base,
        "small": ParagraphStyle("small", parent=base, fontSize=7.6, leading=10.4 if not rtl else 11.2,
                                textColor=MUTED),
        "cell": ParagraphStyle("cell", parent=base, fontSize=7.8, leading=10.2 if not rtl else 11, spaceAfter=0),
        "cell_r": ParagraphStyle("cell_r", parent=base, fontSize=7.8, leading=10.2 if not rtl else 11, spaceAfter=0,
                                 alignment=TA_RIGHT),
        "head": ParagraphStyle("head", parent=base, fontName="WD-Bold", fontSize=7.6, leading=10, spaceAfter=0),
        "h1": ParagraphStyle("h1", parent=base, fontName="WD-Bold", fontSize=15, leading=20, spaceBefore=14,
                             spaceAfter=6),
        "h2": ParagraphStyle("h2", parent=base, fontName="WD-Bold", fontSize=10.4, leading=14, spaceBefore=9,
                             spaceAfter=4),
        "h3": ParagraphStyle("h3", parent=base, fontName="WD-Bold", fontSize=9.2, leading=12.5, spaceBefore=6,
                             spaceAfter=2, keepWithNext=1),
        "bullet": ParagraphStyle("bullet", parent=base, leftIndent=11, bulletIndent=1, spaceAfter=2.5),
        "caption": ParagraphStyle("caption", parent=base, fontSize=7.4, leading=10.4, textColor=MUTED, spaceBefore=2,
                                  spaceAfter=10),
        "cover_over": ParagraphStyle("cover_over", parent=base, fontName="WD-Bold", fontSize=8.5, leading=11,
                                     textColor=ACCENT),
        "cover_title": ParagraphStyle("cover_title", parent=base, fontName="WD-Bold", fontSize=26, leading=34,
                                      spaceBefore=6, spaceAfter=8),
        "cover_sub": ParagraphStyle("cover_sub", parent=base, fontSize=11.5, leading=17, textColor=MUTED),
        "kpi_value": ParagraphStyle("kpi_value", parent=base, fontName="WD-Bold", fontSize=13.5, leading=17,
                                    spaceAfter=1),
        "kpi_label": ParagraphStyle("kpi_label", parent=base, fontSize=7.2, leading=9.6, textColor=MUTED,
                                    spaceAfter=1),
    }


# --- text helpers --------------------------------------------------------------------------

def rng(vals) -> str:
    """'44.8–47.0' for several per-run values, the value itself for one, '—' for none."""
    return f"{num(min(vals))}–{num(max(vals))}" if len(vals) > 1 else (num(vals[0]) if vals else "—")


class _Sanitizer:
    def __init__(self, secrets: list[str], hidden: str):
        self.secrets = [s for s in secrets if s and len(s) >= 2]
        self.hidden = hidden

    def __call__(self, text: str) -> str:
        text = MAC_RE.sub("[MAC]", strip_isolates(str(text)))
        for s in self.secrets:
            text = text.replace(s, self.hidden)
        return text


_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_COLOR = re.compile(r"\{\{(#[0-9a-fA-F]{6})\|(.+?)\}\}")


def _to_rl(markup: str) -> str:
    """Mini-markup -> ReportLab paragraph markup (left-to-right languages)."""
    t = escape(markup)
    t = _CODE.sub(lambda m: f'<font name="WD-Mono" size="7.4">{m.group(1)}</font>', t)
    t = _COLOR.sub(lambda m: f'<font color="{m.group(1)}">{m.group(2)}</font>', t)
    return _BOLD.sub(r"<b>\1</b>", t)


def dot(color: str, word: str) -> str:
    return f"{{{{{color}|●}}}} {word}"


# --- canvas: header, footer, page numbers, fixed timestamp -----------------------------------

class _Stamp:
    def __init__(self, dt: datetime):
        u = dt.astimezone(timezone.utc)
        self.YMDhms = (u.year, u.month, u.day, u.hour, u.minute, u.second)
        self.dhh = self.dmm = 0
        self.t = u.timestamp()
        self.tzname = "UTC"


def _canvas_class(report_no: str, title: str, generated: datetime, tr: Translator):
    gen_txt = f"{generated.astimezone():%Y-%m-%d %H:%M}"
    rtl = tr.rtl
    footer = visual(tr("pdf.footer", date=gen_txt))
    title_v = visual(f"·  {title}") if rtl else f"·  {title}"

    class ReportCanvas(Canvas):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._doc._timeStamp = _Stamp(generated)
            self._pages: list[dict] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                if self._pageNumber > 1:
                    self._decorate(total)
                super().showPage()
            super().save()

        def _decorate(self, total: int) -> None:
            self.saveState()
            top = PAGE_H - 13 * mm
            left, right = MARGIN_X, PAGE_W - MARGIN_X
            brand_w = pdfmetrics.stringWidth("WiFi Doctor", "WD-Bold", 7.6)
            page = visual(tr("pdf.page_of", n=self._pageNumber, total=total))
            if rtl:
                self.setFont("WD-Bold", 7.6)
                self.setFillColor(ACCENT)
                self.drawRightString(right, top, "WiFi Doctor")
                self.setFont("WD", 7.6)
                self.setFillColor(MUTED)
                self.drawRightString(right - brand_w - 4, top, title_v)
                self.drawString(left, top, report_no)
            else:
                self.setFont("WD-Bold", 7.6)
                self.setFillColor(ACCENT)
                self.drawString(left, top, "WiFi Doctor")
                self.setFont("WD", 7.6)
                self.setFillColor(MUTED)
                self.drawString(left + brand_w + 4, top, title_v)
                self.drawRightString(right, top, report_no)
            self.setStrokeColor(RULE)
            self.setLineWidth(0.6)
            self.line(left, top - 5, right, top - 5)
            self.line(left, 14 * mm, right, 14 * mm)
            self.setFont("WD", 7)
            if rtl:
                self.drawRightString(right, 10 * mm, footer)
                self.setFont("WD-Bold", 7.4)
                self.setFillColor(INK)
                self.drawString(left, 10 * mm, page)
            else:
                self.drawString(left, 10 * mm, footer)
                self.setFont("WD-Bold", 7.4)
                self.setFillColor(INK)
                self.drawRightString(right, 10 * mm, page)
            self.restoreState()

    return ReportCanvas


def _cover_decor_for(tr: Translator):
    tagline = visual(tr("pdf.cover_tagline"))
    line1 = visual(tr("pdf.cover_note1"))
    line2 = visual(tr("pdf.cover_note2"))
    rtl = tr.rtl

    def decor(canv: Canvas, _doc) -> None:
        canv.saveState()
        canv.setFillColor(ACCENT)
        canv.rect(PAGE_W - 7 if rtl else 0, 0, 7, PAGE_H, stroke=0, fill=1)  # accent spine
        y = PAGE_H - 30 * mm
        x = PAGE_W - MARGIN_X - 30 if rtl else MARGIN_X
        canv.roundRect(x, y, 30, 30, 7, stroke=0, fill=1)  # logo mark
        canv.setStrokeColor(colors.white)
        canv.setLineWidth(2.1)
        cx, cy = x + 15, y + 8.5
        for r in (6.5, 11.5, 16.5):
            canv.arc(cx - r, cy - r, cx + r, cy + r, startAng=45, extent=90)
        canv.setFillColor(colors.white)
        canv.circle(cx, cy + 0.5, 1.9, stroke=0, fill=1)
        canv.setFillColor(INK)
        canv.setFont("WD-Bold", 15)
        if rtl:
            canv.drawRightString(x - 10, y + 15, "WiFi Doctor")
            canv.setFont("WD", 8.2)
            canv.setFillColor(MUTED)
            canv.drawRightString(x - 10, y + 3, tagline)
        else:
            canv.drawString(x + 40, y + 15, "WiFi Doctor")
            canv.setFont("WD", 8.2)
            canv.setFillColor(MUTED)
            canv.drawString(x + 40, y + 3, tagline)
        canv.setStrokeColor(RULE)
        canv.setLineWidth(0.6)
        canv.line(MARGIN_X, 24 * mm, PAGE_W - MARGIN_X, 24 * mm)
        canv.setFont("WD", 7.2)
        if rtl:
            canv.drawRightString(PAGE_W - MARGIN_X, 18.5 * mm, line1)
            canv.drawRightString(PAGE_W - MARGIN_X, 14.5 * mm, line2)
            canv.drawString(MARGIN_X, 14.5 * mm, f"WiFi Doctor {__version__}")
        else:
            canv.drawString(MARGIN_X, 18.5 * mm, line1)
            canv.drawString(MARGIN_X, 14.5 * mm, line2)
            canv.drawRightString(PAGE_W - MARGIN_X, 14.5 * mm, f"WiFi Doctor {__version__}")
        canv.restoreState()

    return decor


# --- building blocks -----------------------------------------------------------------------

class _Builder:
    def __init__(self, data: ReportData, report_no: str):
        _fonts()
        self.d = data
        self.no = report_no
        self.tr = Translator(data.spec.lang)
        self.rtl = self.tr.rtl
        self.st = _styles(self.rtl)
        secrets = [] if data.spec.show_ssid else sorted({r.context.ssid for r in data.runs if r.context.ssid},
                                                        key=len, reverse=True)
        self.clean = _Sanitizer(secrets, self.tr("pdf.ssid_hidden_inline"))
        self.story: list = []
        self.fig_no = 0
        self.th = load_thresholds()

    def t(self, key: str, **params) -> str:
        return self.tr(key, **params)

    # primitives
    def p(self, markup: str, style: str = "body", bullet: str | None = None):
        text = self.clean(markup)
        if self.rtl:
            return RtlParagraph(text, self.st[style], bullet=bullet)
        if bullet is not None:
            return Paragraph(_to_rl(text), self.st[style], bulletText=bullet)
        return Paragraph(_to_rl(text), self.st[style])

    def cell(self, markup: str, right: bool = False):
        return self.p(markup, "cell_r" if right and not self.rtl else "cell")

    def h1(self, n: int, title: str) -> None:
        num_ = f"{{{{{T['accent']}|{n:02d}}}}}"
        text = f"{title}  {num_}" if self.rtl else f"{num_}  {title}"
        self.story += [CondPageBreak(60 * mm), self.p(text, "h1"),
                       HRFlowable(width="100%", thickness=0.6, color=RULE, spaceBefore=0, spaceAfter=6)]

    def h2(self, title: str) -> None:
        self.story += [CondPageBreak(35 * mm), self.p(title, "h2")]

    def bullets(self, items: list[str]) -> None:
        for it in items:
            self.story.append(self.p(it, "bullet", bullet="•"))

    def table(self, header: list[str], rows: list[list], widths: list[float], *, right: set[int] = frozenset()) -> Table:
        n = len(header)
        if self.rtl:  # columns run right to left
            header = header[::-1]
            rows = [r[::-1] for r in rows]
            widths = widths[::-1]
            right = {n - 1 - i for i in right}
        data = [[self.p(h, "head") for h in header]]
        for r in rows:
            data.append([c if not isinstance(c, str) else self.cell(c, right=i in right) for i, c in enumerate(r)])
        tw = [w * FRAME_W for w in widths]
        tbl = Table(data, colWidths=tw, repeatRows=1, hAlign="RIGHT" if self.rtl else "LEFT")
        style = [("BACKGROUND", (0, 0), (-1, 0), HEAD_BG), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                 ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                 ("LINEBELOW", (0, 0), (-1, 0), 0.8, RULE), ("LINEBELOW", (0, -1), (-1, -1), 0.6, RULE)]
        for i in range(2, len(data), 2):
            style.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
        tbl.setStyle(TableStyle(style))
        return tbl

    def callout(self, markup: str, color: str) -> Table:
        body = self.p(markup)
        bar = ""
        cells, widths = ([body, bar], [FRAME_W - 3.2, 3.2]) if self.rtl else ([bar, body], [3.2, FRAME_W - 3.2])
        tbl = Table([cells], colWidths=widths, hAlign="LEFT")
        bi, ti = (1, 0) if self.rtl else (0, 1)
        tbl.setStyle(TableStyle([("BACKGROUND", (bi, 0), (bi, 0), colors.HexColor(color)),
                                 ("BACKGROUND", (ti, 0), (ti, 0), TINT), ("LEFTPADDING", (ti, 0), (ti, 0), 10),
                                 ("RIGHTPADDING", (ti, 0), (ti, 0), 10),
                                 ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                                 ("LEFTPADDING", (bi, 0), (bi, 0), 0), ("RIGHTPADDING", (bi, 0), (bi, 0), 0)]))
        return tbl

    def kpis(self, items: list[tuple[str, str, str]], cols: int = 4) -> Table:
        """items = (label, value, status)."""
        cells = []
        for label, value, status in items:
            inner = Table([[self.p(value, "kpi_value")], [self.p(label, "kpi_label")],
                           [self.p(self.tag(status), "kpi_label")]], colWidths=[FRAME_W / cols - 8])
            inner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), TINT),
                                       ("LINEABOVE", (0, 0), (-1, 0), 1.6, ACCENT),
                                       ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                                       ("TOPPADDING", (0, 0), (-1, 0), 7),
                                       ("TOPPADDING", (0, 1), (-1, -1), 0), ("BOTTOMPADDING", (0, -1), (-1, -1), 7),
                                       ("BOTTOMPADDING", (0, 0), (-1, -2), 1)]))
            cells.append(inner)
        while len(cells) % cols:
            cells.append("")
        grid = [cells[i:i + cols] for i in range(0, len(cells), cols)]
        if self.rtl:
            grid = [row[::-1] for row in grid]
        tbl = Table(grid, colWidths=[FRAME_W / cols] * cols, hAlign="LEFT")
        tbl.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                                 ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
        return tbl

    def figure(self, png: bytes | None, caption: str, missing: str) -> None:
        if png is None:
            self.story.append(self.p(self.t("pdf.fig_missing", caption=caption, missing=missing), "small"))
            return
        self.fig_no += 1
        w, h = ImageReader(io.BytesIO(png)).getSize()
        img = Image(io.BytesIO(png), width=FRAME_W, height=FRAME_W * h / w)
        self.story.append(KeepTogether([img, self.p(self.t("pdf.figure", n=self.fig_no, caption=caption), "caption")]))

    # vocabulary
    def tag(self, status: str) -> str:
        return dot(STATUS_COLOR.get(status, S["neutral"]), self.t(f"prov.{status}"))

    def state(self, state: str) -> str:
        return dot(STATE_COLOR[state], self.t(f"state.{state}"))

    def sev(self, sev: int) -> str:
        return dot(SEV_COLOR[sev], self.t(f"sev.{sev}"))

    def conf(self, c) -> str:
        return self.t(f"conf.{c}")

    def unit(self, v, unit: str = "") -> str:
        if unit and self._has(f"unit.{unit}"):
            unit = self.t(f"unit.{unit}")
        return f"{num(v)} {unit}".strip() if v is not None else "—"

    def metric_value(self, key: str) -> tuple[str, str]:
        m = self.d.metrics.get(key)
        if m is None or not m.values:
            return "—", "unavailable"
        return self.unit(m.median, m.spec.unit), m.status

    def vis(self, text: str) -> str:
        return visual(text) if self.rtl else text

    def explanation(self, topic: str):
        tp = TOPICS[topic]
        m = self.d.metrics.get(tp.metric_key)
        dl = self.d.metrics["dl_apple"].median
        if m is None or not m.values:
            reason = reason_text(m.reason if m else "", self.d.lang)
            return explain(topic, None, status="unavailable", lang=self.d.lang, prefs=self.d.prefs, reason=reason)
        return explain(topic, m.median, status=m.status, runs=len(m.values), lang=self.d.lang,
                       thresholds=self.th, prefs=self.d.prefs, context={"download": dl})

    def plain_summary(self) -> list[str]:
        """'In plain words': the four or five sentences a non-specialist needs."""
        d = self.d
        out = []
        for topic in ("download", "phy", "rtt_inet", "dns_uncached", "loaded_latency"):
            e = self.explanation(topic)
            if e.status != "unavailable":
                out.append(f"**{e.title}: {e.value_text}** — {e.meaning}")
        if d.metrics["loss_inet_dl"].values or d.metrics["loss_inet_ul"].values:
            out.append(self.t("pdf.plain_icmp"))
        return out

    # --- sections ---------------------------------------------------------------------------

    def cover(self) -> None:
        d, spec = self.d, self.d.spec
        hc = HEALTH_COLOR[d.health.level]
        title = spec.title if spec.title and spec.title != "Network Analysis Report" else self.t("pdf.default_title")
        self.story += [Spacer(1, 50 * mm), self.p(self.t("pdf.cover_over"), "cover_over"),
                       self.p(title, "cover_title"), self.p(self.t("pdf.cover_sub"), "cover_sub"),
                       Spacer(1, 9 * mm)]
        pill = self.callout(f"**{self.t('pdf.health_label')}** {d.health.text('title', d.lang)}", hc)
        self.story += [pill, Spacer(1, 8 * mm)]
        period = f"{d.period_start.astimezone():%Y-%m-%d %H:%M} → {d.period_end.astimezone():%Y-%m-%d %H:%M}"
        runs = ", ".join(f"#{r.run_id}" for r in d.runs[:14]) + (", …" if len(d.runs) > 14 else "")
        meta = [(self.t("pdf.meta.id"), self.no),
                (self.t("pdf.meta.generated"), f"{d.generated_at.astimezone():%Y-%m-%d %H:%M %Z}"),
                (self.t("pdf.meta.period"), period + (f" · {spec.period_label}" if spec.period_label else "")),
                (self.t("pdf.meta.runs"), f"{len(d.runs)} ({runs})"),
                (self.t("pdf.meta.labels"), ", ".join(d.methodology["labels"])),
                (self.t("pdf.meta.language"), self.t("lang.name"))]
        if d.comparison is not None:
            meta.append((self.t("pdf.meta.comparison"),
                         self.t("pdf.meta.comparison_value", base=", ".join(f"#{i}" for i in spec.baseline_ids),
                                after=", ".join(f"#{i}" for i in spec.after_ids))))
        meta.append((self.t("pdf.meta.source"), self.t("pdf.meta.source_value")))
        rows = [[self.p(k, "small"), self.p(v)] for k, v in meta]
        widths = [36 * mm, FRAME_W - 36 * mm]
        if self.rtl:
            rows, widths = [r[::-1] for r in rows], widths[::-1]
        tbl = Table(rows, colWidths=widths, hAlign="LEFT")
        tbl.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.5, RULE), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                 ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        self.story += [tbl, Spacer(1, 10 * mm)]
        glance = []
        for key in ("dl_apple", "ul_apple", "rtt_inet", "rssi"):
            v, s = self.metric_value(key)
            glance.append((self.t(f"pdf.glance.{key}"), v, s))
        self.story += [self.kpis(glance), NextPageTemplate("body"), PageBreak()]

    def executive(self) -> None:
        d = self.d
        self.h1(1, self.t("pdf.s1"))
        n_c, n_s, n_r = len(d.confirmed), len(d.suspected), len(d.under_review)
        summary = self.t("pdf.exec.health", health=d.health.text("title", d.lang), run=d.latest.run_id,
                         runs=len(d.runs))
        summary += " " + self.t("pdf.exec.counts", confirmed=n_c, suspected=n_s, review=n_r)
        if n_c and d.health.level in ("good", "good_unconfirmed"):
            summary += " " + self.t("pdf.exec.good_with_confirmed")
        self.story += [self.callout(summary, HEALTH_COLOR[d.health.level]), Spacer(1, 6)]
        self.h2(self.t("pdf.exec.plain"))
        self.bullets(self.plain_summary() or [self.t("pdf.none_measured")])
        tiles = []
        for key in ("dl_apple", "ul_apple", "rtt_inet", "jit_inet", "loss_inet", "rtt_gw", "rssi", "dns_sys_u"):
            v, s = self.metric_value(key)
            tiles.append((self.t(f"km.{key}"), v, s))
        self.story.append(self.kpis(tiles))
        self.story.append(self.p(self.t("pdf.exec.tiles_note"), "small"))

        counts = area_counts(d.areas)
        self.h2(self.t("pdf.exec.areas", ok=counts.get("ok", 0), total=len(d.areas)))
        main_by_dim: dict[str, str] = {}
        for summ in d.issues:
            main_by_dim.setdefault(str(summ.issue.dimension), summ.issue_title(d.lang))
        rows = [[area_name(dim, d.lang), dot(AREA_COLOR[state], self.t(f"area_state.{state}")),
                 main_by_dim.get(dim, self.t("pdf.exec.no_finding"))] for dim, state in d.areas.items()]
        self.story.append(self.table([self.t("col.area"), self.t("col.status"), self.t("col.main_finding")], rows,
                                     [0.27, 0.15, 0.58]))

        self.h2(self.t("pdf.exec.confirmed"))
        self.story.append(self._issue_table(d.confirmed) if d.confirmed else self.p(self.t("pdf.exec.none_confirmed")))
        self.story.append(self.p(self.t("pdf.exec.confirmed_rule"), "small"))
        self.h2(self.t("pdf.exec.suspected"))
        self.story.append(self._issue_table(d.suspected) if d.suspected else self.p(self.t("common.none")))
        if d.under_review:
            self.h2(self.t("pdf.exec.review"))
            self.story.append(self._issue_table(d.under_review))
            for summ in d.under_review:
                self.story.append(self.p(f"**{summ.issue_title(d.lang)}:** {summ.review(d.lang)}", "small"))
        self.h2(self.t("pdf.exec.unavailable"))
        if d.unavailable:
            self.story.append(self._unavailable_table(d.unavailable[:8]))
            if len(d.unavailable) > 8:
                self.story.append(self.p(self.t("pdf.exec.more_unavailable", n=len(d.unavailable) - 8), "small"))
        else:
            self.story.append(self.p(self.t("pdf.exec.all_available")))

    def _unavailable_table(self, items) -> Table:
        rows = [[self.t(f"mod.{m}"), self.t(f"m.{m}.{x}") if self.tr.lang and self._has(f"m.{m}.{x}") else x,
                 reason_text(r, self.d.lang)] for m, x, r in items]
        return self.table([self.t("col.module"), self.t("col.metric"), self.t("col.why_unavailable")], rows,
                          [0.15, 0.30, 0.55])

    def _has(self, key: str) -> bool:
        from ..i18n import has
        return has(key, "en")

    def _issue_table(self, items) -> Table:
        rows = []
        for s in items:
            rows.append([s.issue_title(self.d.lang), self.sev(int(s.issue.severity)), self.conf(s.issue.confidence),
                         f"{s.runs_with}/{s.runs_total}",
                         self.t(f"layer.{s.solution.layer}") if s.solution else "—"])
        return self.table([self.t("col.problem"), self.t("col.severity"), self.t("col.confidence"),
                           self.t("col.runs"), self.t("col.where")], rows, [0.41, 0.13, 0.13, 0.11, 0.22])

    def environment(self) -> None:
        self.h1(2, self.t("pdf.s2"))
        rows = [[e.label(self.d.lang), self.clean(e.text(self.d.lang)) if not e.value_key else
                 self._env_value(e), self.tag(e.status)] for e in self.d.environment]
        self.story.append(self.table([self.t("col.item"), self.t("col.value"), self.t("col.source")], rows,
                                     [0.28, 0.50, 0.22]))
        self.story.append(self.p(self.t("pdf.env.note"), "small"))

    def _env_value(self, e) -> str:
        params = dict(e.params)
        if "detail" in params:
            return self.t("env.unavailable_reason", detail=reason_text(params["detail"], self.d.lang))
        if "kind_t" in params:
            params["kind"] = self.t(params.pop("kind_t"))
        return self.t(e.value_key, **params)

    def performance(self) -> None:
        d = self.d
        self.h1(3, self.t("pdf.s3"))
        self.h2(self.t("pdf.perf.meaning"))
        rows = []
        for topic in ("download", "upload", "rtt_inet", "rtt_gw", "jitter", "loss", "loaded_latency", "dns_uncached",
                      "rssi", "snr", "phy"):
            e = self.explanation(topic)
            rows.append([e.title, e.value_text, dot(RATING_COLOR[e.rating], e.rating_label), e.meaning])
        self.story.append(self.table([self.t("col.metric"), self.t("col.median"), self.t("col.rating"),
                                      self.t("col.what_this_means")], rows, [0.2, 0.12, 0.15, 0.53]))
        self.story.append(self.p(self.t("pdf.perf.rating_note"), "small"))

        groups = ["speed", "latency", "load", "wifi", "dns"]
        for g in groups:
            rows = []
            for km in KEY_METRICS:
                if km.group != g:
                    continue
                m = d.metrics[km.key]
                if m.values:
                    rng = f"{num(m.minimum)} – {num(m.maximum)} {km.unit}" if len(m.values) > 1 else "—"
                    cv = f"{m.cv_pct:.1f} %" if m.cv_pct is not None else "—"
                    rows.append([km.label(d.lang), self.unit(m.median, km.unit), rng, str(len(m.values)), cv,
                                 self.tag(m.status)])
                else:
                    rows.append([km.label(d.lang), "—", "—", "0", "—", self.tag("unavailable")])
            self.h2(self.t(f"pdf.group.{g}"))
            self.story.append(self.table([self.t("col.metric"), self.t("col.median"), self.t("col.range"),
                                          self.t("col.runs"), self.t("col.cv"), self.t("col.status")], rows,
                                         [0.31, 0.13, 0.21, 0.10, 0.09, 0.16], right={1, 2, 3, 4}))
        self.story.append(self.p(self.t("pdf.perf.cv_note"), "small"))

        self.h2(self.t("pdf.perf.servers"))
        a, c = d.metrics["dl_apple"], d.metrics["dl_cf"]
        if a.values:
            self.story.append(self.p(self.t("pdf.perf.sustained", dl=self.unit(a.median, "Mbps"), n=len(a.values))))
        if c.values:
            ratio = f"{c.median / a.median:.1f}" if a.median else "—"
            self.story.append(self.p(self.t("pdf.perf.short", cf=self.unit(c.median, "Mbps"), ratio=ratio)))
        self.story.append(self.p(self.t("pdf.perf.server_dependence"), "small"))

        self.h2(self.t("pdf.perf.plan"))
        pr = d.prefs
        if pr.plan_down_mbps or pr.plan_up_mbps:
            rows = []
            for key, plan in (("dl_apple", pr.plan_down_mbps), ("ul_apple", pr.plan_up_mbps)):
                m = d.metrics[key]
                pct = f"{100 * m.median / plan:.0f} %" if plan and m.median else "—"
                rows.append([self.t(f"km.{key}"), self.unit(plan, "Mbps") if plan else "—",
                             self.unit(m.median, "Mbps"), pct])
            self.story.append(self.table([self.t("col.direction"), self.t("col.plan_user"), self.t("col.measured"),
                                          self.t("col.share")], rows, [0.4, 0.2, 0.2, 0.2], right={1, 2, 3}))
            self.story.append(self.p(self.t("pdf.perf.plan_note"), "small"))
        else:
            self.story.append(self.p(self.t("pdf.perf.no_plan")))

        self.h2(self.t("pdf.perf.ethernet"))
        e = d.ethernet
        if e:
            rows = [[self.t("km.dl_apple"), self.unit(e["wired_dl"], "Mbps"), self.unit(e["wifi_dl"], "Mbps")],
                    [self.t("km.ul_apple"), self.unit(e["wired_ul"], "Mbps"), self.unit(e["wifi_ul"], "Mbps")]]
            self.story.append(self.table([self.t("col.metric"), self.t("col.ethernet", n=len(e["wired_runs"])),
                                          self.t("col.wifi", n=len(e["wifi_runs"]))], rows, [0.5, 0.25, 0.25],
                                         right={1, 2}))
        else:
            self.story.append(self.p(self.t("pdf.perf.no_ethernet")))

        self.time_of_day()

        self.h2(self.t("pdf.perf.idle_loaded"))
        if d.idle_vs_loaded:
            rows = [[self.t(f"target.{r['target']}"), self.unit(r["idle_ms"], "ms"), self.unit(r["download_ms"], "ms"),
                     self.unit(r["upload_ms"], "ms"), self.unit(r["loss_dl_pct"], "%"), self.unit(r["loss_ul_pct"], "%")]
                    for r in d.idle_vs_loaded]
            self.story.append(self.table([self.t("col.target"), self.t("col.idle_rtt"), self.t("col.rtt_dl"),
                                          self.t("col.rtt_ul"), self.t("col.loss_dl"), self.t("col.loss_ul")], rows,
                                         [0.15, 0.15, 0.18, 0.16, 0.19, 0.17], right={1, 2, 3, 4, 5}))
            self.story.append(self.p(self.t("pdf.perf.idle_loaded_note"), "small"))
        else:
            self.story.append(self.p(self.t("pdf.perf.no_load")))

        self.h2(self.t("pdf.perf.dns"))
        if d.dns:
            rows = [[r["resolver"] + (f" ({self.t('word.system')})" if r["system"] else ""),
                     self.unit(r["cached_ms"], "ms"), self.unit(r["uncached_ms"], "ms"), self.unit(r["first_ms"], "ms"),
                     str(r["runs"])] for r in d.dns]
            self.story.append(self.table([self.t("col.resolver"), self.t("col.cached"), self.t("col.uncached"),
                                          self.t("col.first"), self.t("col.runs")], rows,
                                         [0.34, 0.17, 0.17, 0.17, 0.15], right={1, 2, 3, 4}))
            self.story.append(self.p(self.t("pdf.perf.dns_note"), "small"))
        else:
            self.story.append(self.p(self.t("pdf.perf.no_dns")))

        if d.comparison is not None:
            self.h2(self.t("pdf.perf.before_after"))
            comps = d.comparison
            if comps:
                rows = [[self.t(f"spec.{c.module}.{c.metric}"), self.unit(c.baseline_median, c.unit), str(c.baseline_n),
                         self.unit(c.after_median, c.unit), str(c.after_n), self.unit(c.change, c.unit),
                         num(c.p_adjusted) if c.p_adjusted is not None else "—",
                         self.t(OUTCOME_KEY[outcome(c)])] for c in comps]
                self.story.append(self.table([self.t("col.metric"), self.t("col.baseline"), "n", self.t("col.after"),
                                              "n", self.t("col.change"), self.t("col.p_holm"), self.t("col.verdict")],
                                             rows, [0.24, 0.12, 0.05, 0.12, 0.05, 0.11, 0.09, 0.22],
                                             right={1, 2, 3, 4, 5, 6}))
                self.story.append(self.p(self.t("pdf.perf.before_after_note"), "small"))
            else:
                self.story.append(self.p(self.t("pdf.perf.no_common")))

    def time_of_day(self) -> None:
        d = self.d
        self.h2(self.t("pdf.tod.title"))
        tod = d.tod
        if tod is None:
            self.story.append(self.p(self.t("pdf.tod.none")))
            return
        self.story.append(self.p(self.t("pdf.tod.intro", day=len(tod.day_runs), evening=len(tod.evening_runs),
                                        minp=num(tod.min_possible_p) if tod.min_possible_p else "—")))
        rows = []
        for r in tod.rows:
            rows.append([self.t(f"km.{r.spec.key}"), f"{self.unit(r.day_median, r.spec.unit)} ({rng(r.day_values)})",
                         f"{self.unit(r.evening_median, r.spec.unit)} ({rng(r.evening_values)})",
                         self.unit(r.change, r.spec.unit), num(r.p_value) if r.p_value is not None else "—",
                         self.t(f"tod.verdict.{r.verdict.replace(' ', '_')}", direction=self.t(f"tod.dir.{r.direction}"))])
        self.story.append(self.table([self.t("col.metric"), self.t("col.day"), self.t("col.evening"),
                                      self.t("col.change"), "p", self.t("col.verdict")], rows,
                                     [0.25, 0.17, 0.17, 0.11, 0.07, 0.23], right={1, 2, 3, 4}))
        self.story.append(self.p(self.t("pdf.tod.note"), "small"))

    def charts_section(self) -> None:
        d = self.d
        self.h1(4, self.t("pdf.s4"))
        m = d.metrics
        v = self.vis
        self.figure(charts.line_chart([m["dl_apple"], m["ul_apple"], m["dl_cf"]],
                                      [v(self.t("km.dl_apple")), v(self.t("km.ul_apple")), v(self.t("km.dl_cf"))], "Mbps"),
                    self.t("pdf.fig.speed"), self.t("pdf.fig.need_speed"))
        self.figure(charts.line_chart([m["rtt_gw"], m["rtt_inet"], m["jit_inet"]],
                                      [v(self.t("km.rtt_gw")), v(self.t("km.rtt_inet")), v(self.t("km.jit_inet"))], "ms"),
                    self.t("pdf.fig.latency"), self.t("pdf.fig.need_latency"))
        if d.idle_vs_loaded:
            cats = [v(self.t(f"target.{r['target']}")) for r in d.idle_vs_loaded]
            self.figure(charts.grouped_bars(cats, {v(self.t("word.idle")): [r["idle_ms"] for r in d.idle_vs_loaded],
                                                   v(self.t("word.during_dl")): [r["download_ms"] for r in d.idle_vs_loaded],
                                                   v(self.t("word.during_ul")): [r["upload_ms"] for r in d.idle_vs_loaded]},
                                            v(self.t("pdf.fig.median_rtt")), height=2.2),
                        self.t("pdf.fig.idle_loaded"), self.t("pdf.fig.need_speed"))
        self.figure(charts.line_chart([m["rssi"]], [v(self.t("km.rssi"))], "dBm", zero=False,
                                      references=[(self.th.rssi_fair, v(self.t("pdf.fig.ref_fair", v=num(self.th.rssi_fair)))),
                                                  (self.th.rssi_weak, v(self.t("pdf.fig.ref_weak", v=num(self.th.rssi_weak))))],
                                      height=2.1),
                    self.t("pdf.fig.signal"), self.t("pdf.fig.need_wifi"))
        if d.dns:
            names = [r["resolver"] + (f" ({v(self.t('word.system'))})" if r["system"] else "") for r in d.dns]
            self.figure(charts.grouped_bars(names, {v(self.t("col.cached")): [r["cached_ms"] for r in d.dns],
                                                    v(self.t("col.uncached")): [r["uncached_ms"] for r in d.dns]},
                                            v(self.t("pdf.fig.median_dns")), horizontal=True,
                                            height=max(1.6, 0.42 * len(names) + 0.6)),
                        self.t("pdf.fig.dns"), self.t("pdf.fig.need_dns"))
        if d.tod is not None:
            rows = [r for r in d.tod.rows if r.spec.key in ("dl_apple", "ul_apple")]
            if rows:
                self.figure(charts.grouped_bars([v(self.t(f"km.{r.spec.key}")) for r in rows],
                                                {v(self.t("col.day")): [r.day_median for r in rows],
                                                 v(self.t("col.evening")): [r.evening_median for r in rows]},
                                                "Mbps", height=2.0),
                            self.t("pdf.fig.tod"), self.t("pdf.fig.need_speed"))
        if d.comparison:
            rows = []
            for c in d.comparison:
                if c.change_pct is None:
                    continue
                rows.append((v(self.t(f"spec.{c.module}.{c.metric}")),
                             c.change_pct if c.better == "higher" else -c.change_pct, c.verdict))
            self.figure(charts.change_chart(rows, xlabel=v(self.t("pdf.fig.change_axis"))), self.t("pdf.fig.change"),
                        self.t("pdf.fig.need_comparison"))

    def root_cause(self) -> None:
        d = self.d
        self.h1(5, self.t("pdf.s5"))
        self.story.append(self.p(self.t("pdf.rc.intro")))
        by_layer: dict[str, list[str]] = {}
        for s in d.issues:
            by_layer.setdefault(s.solution.layer if s.solution else "measurement", []).append(
                f"{s.issue_title(d.lang)} ({self.t(f'state.{s.state}')})")
        rows = [[self.t(f"layer.{layer}"), "; ".join(by_layer.get(layer, [])) or self.t("pdf.rc.no_finding")]
                for layer in ("mac", "wifi", "router", "isp", "external")]
        self.story.append(self.table([self.t("col.where"), self.t("col.findings")], rows, [0.3, 0.7]))
        self.story.append(Spacer(1, 4))
        if not d.issues:
            self.story.append(self.p(self.t("pdf.rc.none")))
        for s in d.issues:
            i = s.issue
            meta = " · ".join([self.sev(int(i.severity)), self.state(s.state),
                               self.t("pdf.rc.conf", conf=self.conf(i.confidence)),
                               self.t("pdf.rc.seen", n=s.runs_with, total=s.runs_total),
                               self.t("pdf.rc.where", where=self.t(f"layer.{s.solution.layer}") if s.solution else "—")])
            block = [self.p(s.issue_title(d.lang), "h3"), self.p(meta, "small")]
            if i.evidence:
                block.append(self.table([self.t("col.evidence"), self.t("col.value"), self.t("col.status")],
                                        [[self._evidence(e), self.unit(e.value, e.unit) if isinstance(e.value, (int, float))
                                          else str(e.value), self.tag(str(e.status))] for e in i.evidence],
                                        [0.55, 0.22, 0.23]))
            block.append(self.p(f"**{self.t('pdf.rc.cause', conf=self.conf(i.confidence))}** "
                                f"{s.issue_text('cause', d.lang)}"))
            if s.solution:
                block.append(self.p(f"**{self.t('pdf.rc.impact')}** {s.solution.text('impact', d.lang)}"))
            if s.under_review:
                block.append(self.p(f"**{self.t('pdf.rc.note')}** {s.review(d.lang)}", "small"))
            self.story.append(KeepTogether(block[:3]))
            self.story += block[3:] + [Spacer(1, 4)]
        if d.observations:
            self.h2(self.t("pdf.rc.observations"))
            from ..analysis.recommendations import issue_text
            self.bullets([f"**{issue_text(o, 'title', d.lang)}** — {issue_text(o, 'cause', d.lang)}"
                          for o in d.observations])

    def _evidence(self, e) -> str:
        from ..analysis.rules import evidence_text
        return evidence_text(e, self.d.lang)

    def recommendations(self) -> None:
        d = self.d
        self.h1(6, self.t("pdf.s6"))
        self.h2(self.t("pdf.rec.plan"))
        self.story.append(self.p(self.t("pdf.rec.plan_intro")))
        rows = []
        for step in d.plan:
            rows.append([str(step.order), step.text("title", d.lang), self.t(f"opt.status.{step.status}"),
                         self.t(f"opt.evidence.{step.evidence}"), dot(RISK_COLOR.get(step.spec.risk, S["neutral"]),
                                                                      self.t(f"risk.{step.spec.risk}")),
                         self.t(f"cost.{step.spec.cost}"), self.t(f"opt.actor.{step.spec.actor}")])
        self.story.append(self.table(["#", self.t("col.step"), self.t("col.status"), self.t("col.evidence_strength"),
                                      self.t("col.risk"), self.t("col.cost"), self.t("col.who")], rows,
                                     [0.05, 0.33, 0.12, 0.12, 0.12, 0.11, 0.15]))
        for step in d.plan:
            if step.status in ("todo", "waiting"):
                block = [self.p(f"{step.order}. {step.text('title', d.lang)}", "h3"),
                         self.p(f"**{self.t('field.status')}** {step.status_text(d.lang)}"),
                         self.p(f"**{self.t('field.hypothesis')}** {step.text('hypothesis', d.lang)}"),
                         self.p(f"**{self.t('field.prereq')}** {step.text('prereq', d.lang)}"),
                         self.p(f"**{self.t('field.steps')}** {step.text('steps', d.lang)}"),
                         self.p(f"**{self.t('field.rollback')}** {step.text('rollback', d.lang)}"),
                         self.p(f"**{self.t('field.verify')}** {step.text('verify', d.lang)}"),
                         self.p(f"**{self.t('field.benefit')}** {step.text('benefit', d.lang)}")]
                self.story.append(KeepTogether(block[:3]))
                self.story += block[3:]
        self.h2(self.t("pdf.rec.catalogue"))
        self.story.append(self.p(self.t("optp.cat_intro")))
        self.story.append(self.table(
            [self.t("col.opportunity"), self.t("col.verdict"), self.t("col.evidence_strength"), self.t("col.why")],
            [[self.p(f"**{e.text('title', d.lang)}**", "cell"),
              dot(VERDICT_COLOR[e.verdict], self.t(f"cat.verdict.{e.verdict}")),
              self.t(f"opt.evidence.{e.evidence}"), e.why(d.lang)] for e in d.catalogue], [0.26, 0.17, 0.12, 0.45]))
        self.h2(self.t("pdf.rec.findings"))
        sols = [s.solution for s in d.issues if s.solution and not s.under_review]
        if not sols:
            self.story.append(self.p(self.t("pdf.rec.none")))
            return
        rows = [[str(n), s.text("title", d.lang), s.text("who", d.lang),
                 dot(RISK_COLOR.get(s.risk, S["neutral"]), self.t(f"risk.{s.risk}")), s.text("benefit", d.lang)]
                for n, s in enumerate(sols, start=1)]
        self.story.append(self.table(["#", self.t("col.opportunity"), self.t("col.who"), self.t("col.risk"),
                                      self.t("col.benefit")], rows, [0.05, 0.31, 0.16, 0.12, 0.36]))
        self.story.append(self.p(self.t("pdf.rec.rule"), "small"))
        for n, s in enumerate(sols, start=1):
            block = [self.p(f"{n}. {s.text('title', d.lang)}", "h3"),
                     self.p(f"**{self.t('field.prereq')}** {s.text('prereq', d.lang)}"),
                     self.p(f"**{self.t('field.steps')}** {s.text('steps', d.lang)}"),
                     self.p(f"**{self.t('field.rollback')}** {s.text('rollback', d.lang)}"),
                     self.p(f"**{self.t('field.verify')}** {s.text('verify', d.lang)}")]
            self.story.append(KeepTogether(block))

    def methodology(self) -> None:
        d, m = self.d, self.d.methodology
        self.h1(7, self.t("pdf.s7"))
        self.h2(self.t("pdf.meth.volume"))
        hours = ", ".join(f"{h:02d}h" for h in m["hours"]) or "—"
        rows = [[self.t("pdf.meth.runs"), str(m["runs"])], [self.t("pdf.meth.labels"), ", ".join(m["labels"])],
                [self.t("pdf.meth.profiles"), ", ".join(self.t(f"app.profile.{x}") if x in ("quick", "full") else x
                                                         for x in m["profiles"])],
                [self.t("pdf.meth.interfaces"), ", ".join(m["interfaces"])],
                [self.t("pdf.meth.period"),
                 f"{d.period_start.astimezone():%Y-%m-%d %H:%M} → {d.period_end.astimezone():%Y-%m-%d %H:%M}"],
                [self.t("pdf.meth.hours"), hours], [self.t("pdf.meth.pings"), f"{m['pings']:,}"],
                [self.t("pdf.meth.dns"), f"{m['dns_queries']:,}"], [self.t("pdf.meth.rounds"), str(m["speed_rounds"])],
                [self.t("pdf.meth.snapshots"), str(m["wifi_snapshots"])],
                [self.t("pdf.meth.modules"), ", ".join(self.t(f"mod.{x}") for x in m["modules"])]]
        self.story.append(self.table([self.t("col.item"), self.t("col.value")], rows, [0.35, 0.65]))
        self.h2(self.t("pdf.meth.stats"))
        self.bullets([self.t(f"pdf.meth.stat{i}") for i in range(1, 6)])
        self.h2(self.t("pdf.meth.labels_title"))
        self.bullets([f"**{self.t(f'evlabel.{k}')}** — {self.t(f'evlabel.{k}.def')}" for k in
                      ("measured", "estimated", "user_provided", "confirmed", "suspected", "under_review",
                       "unavailable")])
        self.h2(self.t("pdf.meth.caveats"))
        self.bullets([c.text(d.lang) for c in d.caveats])
        self.h2(self.t("pdf.meth.hypotheses"))
        if d.hypotheses:
            from ..analysis.recommendations import issue_text
            self.bullets([f"**{issue_text(i, 'title', d.lang)}** — {issue_text(i, 'cause', d.lang)}"
                          for i in d.hypotheses])
        else:
            self.story.append(self.p(self.t("pdf.meth.no_hypotheses")))
        self.h2(self.t("pdf.meth.quality"))
        if d.data_quality:
            items = []
            for q in d.data_quality[:15]:
                runs = ", ".join(f"#{i}" for i in q.run_ids)
                items.append(f"**{self.t(f'dq.kind.{q.kind}')} · {self.t(f'mod.{q.module}')}** ({runs}): "
                             f"{q.text(d.lang)}")
            self.bullets(items)
            if len(d.data_quality) > 15:
                self.story.append(self.p(self.t("pdf.meth.more_quality", n=len(d.data_quality) - 15), "small"))
        else:
            self.story.append(self.p(self.t("pdf.meth.no_quality")))
        if d.unavailable:
            self.h2(self.t("pdf.meth.all_unavailable"))
            self.story.append(self._unavailable_table(d.unavailable))

    def conclusion(self) -> None:
        d = self.d
        self.h1(8, self.t("pdf.s8"))
        local = [s for s in d.issues if s.solution and s.solution.actionable_locally and s.solution.risk != "none"
                 and not s.under_review]
        remote = [s for s in d.issues if s.solution and s.solution.layer in ("isp", "external") and not s.under_review]
        a, b = f"{d.period_start.astimezone():%Y-%m-%d}", f"{d.period_end.astimezone():%Y-%m-%d}"
        text = self.t("pdf.concl.intro", runs=len(d.runs), period=a if a == b else f"{a} → {b}",
                      health=d.health.text("title", d.lang))
        ranked = [s for s in d.issues if not s.under_review]
        if ranked:
            top = ranked[0]
            text += " " + self.t("pdf.concl.top", title=top.issue_title(d.lang), state=self.t(f"state.{top.state}"),
                                 where=self.t(f"layer.{top.solution.layer}") if top.solution else "—")
        text += " " + self.t("pdf.concl.counts", local=len(local), remote=len(remote))
        if not local:
            text += " " + self.t("pdf.concl.no_local")
        text += " " + self.t("pdf.concl.proof")
        self.story.append(self.p(text))
        self.h2(self.t("pdf.concl.roadmap"))
        if d.roadmap:
            for n, step in enumerate(d.roadmap, start=1):
                params = dict(step.params)
                if "step_t" in params:
                    params["step"] = self.t(params.pop("step_t"))
                self.story.append(self.p(self.t(step.key, **params), "bullet", bullet=f"{n}."))
        else:
            self.story.append(self.p(self.t("pdf.concl.keep")))
        self.h2(self.t("pdf.concl.phy"))
        self.story.append(self.p(phy_vs_internet(d.metrics["phy"].median, d.metrics["dl_apple"].median, d.lang,
                                                 self.th)))

    def appendix(self) -> None:
        self.h1(9, self.t("pdf.s9"))
        rows = [[term, definition] for _, term, definition in glossary(self.d.lang)]
        self.story.append(self.table([self.t("col.term"), self.t("col.definition")], rows, [0.25, 0.75]))

    def build(self) -> list:
        self.cover()
        self.executive()
        self.environment()
        self.performance()
        self.charts_section()
        self.root_cause()
        self.recommendations()
        self.methodology()
        self.conclusion()
        self.appendix()
        return self.story


def render_pdf(data: ReportData, report_no: str) -> bytes:
    """Render the report; same data, language, report number and generation time → identical bytes."""
    b = _Builder(data, report_no)
    story = b.build()
    tr = b.tr
    title = data.spec.title if data.spec.title and data.spec.title != "Network Analysis Report" \
        else tr("pdf.default_title")
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, leftMargin=MARGIN_X, rightMargin=MARGIN_X, topMargin=22 * mm,
                          bottomMargin=20 * mm, title=f"{title} — {report_no}", author="WiFi Doctor",
                          subject=tr("pdf.meta_subject"), creator=f"WiFi Doctor {__version__}",
                          producer=f"WiFi Doctor {__version__}", keywords="", invariant=1, lang=data.spec.lang)
    cover = Frame(MARGIN_X, 30 * mm, FRAME_W, PAGE_H - 30 * mm - 22 * mm, id="cover", leftPadding=0, rightPadding=0)
    body = Frame(MARGIN_X, 20 * mm, FRAME_W, PAGE_H - 42 * mm, id="body", leftPadding=0, rightPadding=0)
    doc.addPageTemplates([PageTemplate("cover", [cover], onPage=_cover_decor_for(tr)), PageTemplate("body", [body])])
    doc.build(story, canvasmaker=_canvas_class(report_no, title, data.generated_at, tr))
    return buf.getvalue()
