"""Right-to-left (Arabic) text for the PDF report and static charts.

ReportLab's own bidi support needs ``rlbidi`` (not installable from PyPI), so Arabic
paragraphs are laid out here: Arabic letters are shaped with ``arabic-reshaper``, each line
is wrapped in logical order, then words are placed from the right edge. Runs of Latin words,
numbers, units, IP addresses and commands keep their left-to-right order inside the line
(simplified Unicode bidi algorithm at word level), so "46.7 Mbps" or ``sudo wdutil info``
stay readable.

Supported mini-markup (shared with the left-to-right renderer): ``**bold**``, ```code```
and ``{{#rrggbb|text}}`` for a coloured run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from itertools import takewhile

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Flowable

from ..i18n import LRI, PDI, strip_isolates

ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_ISOLATED = re.compile(f"{LRI}([^{LRI}{PDI}]*){PDI}")
STRONG_LTR = re.compile(r"[A-Za-z0-9À-ɏ]")
_TOKEN = re.compile(r"\*\*(.+?)\*\*|`([^`]+)`|\{\{(#[0-9a-fA-F]{6})\|(.+?)\}\}")


def has_rtl(text: str) -> bool:
    return bool(ARABIC.search(text or ""))


@lru_cache(maxsize=8192)
def _shape(text: str) -> str:
    """Joined Arabic letters in visual order. Cached: a report repeats the same words many times."""
    return get_display(arabic_reshaper.reshape(text), base_dir="R")


def visual(text: str) -> str:
    """One line of mixed text in visual order (for canvas strings and chart labels)."""
    if not has_rtl(text):
        return strip_isolates(text)
    # An isolated value ("46.7 Mbps") moves as one left-to-right block, as in a browser: it is
    # replaced by one strong-LTR private character during the bidi pass, then put back.
    held: list[str] = []

    def hold(m: re.Match[str]) -> str:
        held.append(m.group(1))
        return chr(0xE000 + len(held) - 1)

    out = _shape(strip_isolates(_ISOLATED.sub(hold, text)))
    for i, value in enumerate(held):
        out = out.replace(chr(0xE000 + i), value)
    return out


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    mono: bool = False
    color: str | None = None


def parse(markup: str) -> list[Run]:
    out: list[Run] = []
    pos = 0
    for m in _TOKEN.finditer(markup):
        if m.start() > pos:
            out.append(Run(markup[pos:m.start()]))
        if m.group(1) is not None:
            out.append(Run(m.group(1), bold=True))
        elif m.group(2) is not None:
            out.append(Run(m.group(2), mono=True))
        else:
            out.append(Run(m.group(4), color=m.group(3)))
        pos = m.end()
    if pos < len(markup):
        out.append(Run(markup[pos:]))
    return out


@dataclass
class Chunk:
    text: str          # logical text
    run: Run
    font: str
    size: float
    width: float = 0.0
    shaped: str = ""   # visual glyph string
    inside: bool = False  # closing bracket that stays inside its left-to-right block

    def __post_init__(self) -> None:
        if has_rtl(self.text):
            self.shaped = _shape(self.text)
        else:
            self.shaped = self.text
        self.width = stringWidth(self.shaped, self.font, self.size)

    @property
    def neutral(self) -> bool:
        return not self.inside and not self.run.mono and not _has_letters(self.text) and not STRONG_LTR.search(self.text)

    @property
    def edge(self) -> bool:
        """Only punctuation that may leave a value ("%" may not)."""
        return self.neutral and not self.text.strip(_EDGE_CHARS)


# Punctuation that follows the paragraph direction when it touches the edge of a Latin run, as
# the Unicode bidi algorithm does for neutrals ("(1)." after Arabic text). Signs, "%", "/" and
# "#" belong to the value and are not listed.
_EDGE = r".,;:!?()\[\]{}«»\"'…،؛؟"
_EDGE_CHARS = _EDGE.replace("\\", "")
_ARABIC_PUNCT = str.maketrans("", "", "،؛؟")
_SPLIT = re.compile(rf"^([{_EDGE}]*)(.*?)([{_EDGE}]*)$", re.S)
_MIRROR = str.maketrans("()[]{}«»<>", ")(][}{»«><")


def _has_letters(text: str) -> bool:
    """Arabic letters, not only an Arabic comma: "Doctor،" is a Latin word."""
    return has_rtl(text.translate(_ARABIC_PUNCT))


def _mirrored(text: str) -> str:
    """Neutral characters as they look in a right-to-left run: reversed, brackets mirrored."""
    return text[::-1].translate(_MIRROR)


def _pieces(part: str, mono: bool) -> list[str]:
    """Split edge punctuation from a Latin token so each piece can take its own direction."""
    if mono or _has_letters(part):
        return [part]
    m = _SPLIT.match(part)
    assert m is not None
    return [p for p in m.groups() if p]


@dataclass
class Word:
    chunks: list[Chunk]

    @property
    def width(self) -> float:
        return sum(c.width for c in self.chunks)

    @property
    def text(self) -> str:
        return "".join(c.text for c in self.chunks)

    @property
    def closed(self) -> bool:
        """Something with punctuation attached to its end, e.g. "(PHY):" or "%،"."""
        return len(self.chunks) > 1 and self.chunks[-1].edge

    @property
    def direction(self) -> str:
        if _has_letters(self.text):
            return "R"
        return "L" if STRONG_LTR.search(self.text) else "N"


def words(markup: str, fonts: dict[str, str], size: float, mono_size: float | None = None) -> list[Word]:
    """Split mini-markup into words (a word may mix styles, e.g. a coloured dot and text)."""
    out: list[Word] = []
    cur: list[Chunk] = []
    for run in parse(markup):
        font = fonts["mono"] if run.mono else fonts["bold"] if run.bold else fonts["regular"]
        sz = (mono_size or size) if run.mono else size
        parts = re.split(r"(\s+)", run.text)
        for part in parts:
            if not part:
                continue
            if part.isspace():
                if cur:
                    out.append(Word(cur))
                    cur = []
                continue
            cur.extend(Chunk(p, run, font, sz) for p in _pieces(part, run.mono))
    if cur:
        out.append(Word(cur))
    return out


def wrap(ws: list[Word], width: float, space: float) -> list[list[Word]]:
    lines: list[list[Word]] = []
    cur: list[Word] = []
    used = 0.0
    for w in ws:
        add = w.width + (space if cur else 0)
        if cur and used + add > width:
            lines.append(cur)
            cur, used = [w], w.width
        else:
            cur.append(w)
            used += add
    if cur:
        lines.append(cur)
    return lines


def _resolve(line: list[Word]) -> list[str]:
    dirs = [w.direction for w in line]
    out = []
    for i, d in enumerate(dirs):
        if d != "N":
            out.append(d)
            continue
        prev = next((x for x in reversed(dirs[:i]) if x != "N"), "R")
        nxt = next((x for x in dirs[i + 1:] if x != "N"), "R")
        # "80 ← 40" is written to be read from the right: the arrow keeps the paragraph direction
        out.append("L" if prev == nxt == "L" and "←" not in line[i].text else "R")
    return out


def _close_inside(block: list[Word], head: list[Chunk]) -> list[Word]:
    """Keep a closing bracket with its opening one: in "DNS (#1, #2):" only ":" leaves the block."""
    last = block[-1].chunks[-1]
    inner = "".join(c.text for w in block for c in w.chunks if c is not last and all(c is not h for h in head))
    k = 0
    for opening, closing in ("()", "[]", "«»"):
        if inner.count(opening) > inner.count(closing) and closing in last.text:
            k = max(k, last.text.index(closing) + 1)
    if not k or not last.edge:
        return block
    inside = Chunk(last.text[:k], last.run, last.font, last.size, inside=True)
    rest = [Chunk(last.text[k:], last.run, last.font, last.size)] if last.text[k:] else []
    return [*block[:-1], Word([*block[-1].chunks[:-1], inside, *rest])]


def draw_line(canv, line: list[Word], right: float, y: float, space: float, default_color) -> None:
    """Place one wrapped line from the right edge, keeping left-to-right runs in order."""
    dirs = _resolve(line)
    mixed = any(_has_letters(w.text) for w in line)
    x = right
    i = 0
    while i < len(line):
        if dirs[i] == "R":
            w = line[i]
            x -= w.width
            cx = x + w.width
            for c in w.chunks:  # chunks of an RTL word run right to left
                cx -= c.width
                _draw_chunk(canv, c, cx, y, default_color, rtl=True)
            x -= space
            i += 1
            continue
        j = i + 1
        # "(PHY): 300 Mbps" is a label then a value, "`x`. 4)" the end of one item and the next
        # number: punctuation attached to a word, then a number, ends the Latin run. A separator
        # standing alone ("2.75 – 3.16 ms") does not: a range keeps its order.
        while j < len(line) and dirs[j] == "L" and not (line[j - 1].closed and line[j].text[:1].isdigit()):
            j += 1
        block = line[i:j]
        bw = sum(w.width for w in block) + space * (len(block) - 1)
        # edge punctuation sits outside the block: the opening part on its right, the closing on its left
        # (a line with no Arabic at all, e.g. "8 (#1, #2)", is simply left to right)
        head = list(takewhile(lambda c: c.edge, block[0].chunks)) if mixed else []
        if mixed:
            block = _close_inside(block, head)
        tail = list(takewhile(lambda c: c.edge, reversed(block[-1].chunks))) if mixed else []
        cx = x
        for c in head:
            cx -= c.width
            _draw_chunk(canv, c, cx, y, default_color, rtl=True)
        x -= bw
        cx = x
        for c in tail:
            _draw_chunk(canv, c, cx, y, default_color, rtl=True)
            cx += c.width
        outside = {id(c) for c in (*head, *tail)}
        for w in block:
            for c in w.chunks:
                if id(c) not in outside:
                    _draw_chunk(canv, c, cx, y, default_color)
                    cx += c.width
            cx += space
        x -= space
        i = j


def _draw_chunk(canv, c: Chunk, x: float, y: float, default_color, *, rtl: bool = False) -> None:
    canv.setFont(c.font, c.size)
    if c.run.color:
        from reportlab.lib import colors
        canv.setFillColor(colors.HexColor(c.run.color))
    else:
        canv.setFillColor(default_color)
    canv.drawString(x, y, _mirrored(c.text) if rtl and c.neutral else c.shaped)


class RtlParagraph(Flowable):
    """A right-aligned, right-to-left paragraph using a ParagraphStyle's font, size and leading."""

    def __init__(self, markup: str, style, *, bullet: str | None = None, fonts: dict[str, str] | None = None,
                 _lines: list[list[Word]] | None = None):
        super().__init__()
        self.markup = markup
        self.style = style
        self.bullet = bullet
        self.fonts = fonts or {"regular": style.fontName, "bold": "WD-Bold", "mono": "WD-Mono"}
        if style.fontName.endswith("Bold"):
            self.fonts = {**self.fonts, "regular": style.fontName}
        self._lines = _lines
        self._width = 0.0

    @property
    def indent(self) -> float:
        return getattr(self.style, "leftIndent", 0) or 0

    def _space(self) -> float:
        return stringWidth(" ", self.fonts["regular"], self.style.fontSize)

    def wrap(self, aw: float, ah: float):
        self._width = aw
        if self._lines is None:
            ws = words(self.markup, self.fonts, self.style.fontSize, self.style.fontSize * 0.92)
            self._lines = wrap(ws, max(10.0, aw - self.indent), self._space()) or [[]]
        self.height = len(self._lines) * self.style.leading
        return aw, self.height

    def split(self, aw: float, ah: float):
        self.wrap(aw, ah)
        fit = int(ah // self.style.leading)
        if fit <= 0 or fit >= len(self._lines or []):
            return [] if fit <= 0 else [self]
        a = RtlParagraph(self.markup, self.style, bullet=self.bullet, fonts=self.fonts, _lines=self._lines[:fit])
        b = RtlParagraph(self.markup, self.style, bullet=None, fonts=self.fonts, _lines=self._lines[fit:])
        return [a, b]

    def getSpaceBefore(self) -> float:
        return self.style.spaceBefore

    def getSpaceAfter(self) -> float:
        return self.style.spaceAfter

    def draw(self) -> None:
        canv = self.canv
        st = self.style
        right = self._width - self.indent
        space = self._space()
        for n, line in enumerate(self._lines or []):
            y = self.height - (n + 1) * st.leading + (st.leading - st.fontSize) * 0.6
            draw_line(canv, line, right, y, space, st.textColor)
            if n == 0 and self.bullet:
                canv.setFont(self.fonts["regular"], st.fontSize)
                canv.setFillColor(st.textColor)
                canv.drawRightString(self._width - 1, y, visual(self.bullet))
