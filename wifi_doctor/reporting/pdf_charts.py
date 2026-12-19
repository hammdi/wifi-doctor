"""Static charts for the PDF report (matplotlib, Agg canvas, no global pyplot state).

Charts are always rendered on white (the report is printable whatever the dashboard
theme is) with the light steps of the validated palette, one y-axis per chart, 2 px
lines, ≥ 8 px markers, direct end labels for line series, and reference lines dotted
and labelled. Output is deterministic PNG (no timestamps in metadata).
"""

from __future__ import annotations

import io
import os
from typing import Sequence

import matplotlib
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg

from ..core.palette import SERIES, STATUS, TOKENS
from .rtl import visual
from .analytics import MetricSummary

T = TOKENS["light"]
PAL = SERIES["light"]
FONT_DIR = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
DPI = 200

_RC = {
    "font.family": "DejaVu Sans", "font.size": 7.5, "axes.edgecolor": T["grid"], "axes.labelcolor": T["muted"],
    "axes.titlesize": 8.5, "xtick.color": T["muted"], "ytick.color": T["muted"], "axes.linewidth": 0.8,
    "svg.hashsalt": "wifi-doctor",
}


def _fig(width_in: float = 6.7, height_in: float = 2.5) -> tuple[Figure, Axes]:
    with matplotlib.rc_context(_RC):
        fig = Figure(figsize=(width_in, height_in), dpi=DPI, facecolor="white")
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(111)
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(T["grid"])
    ax.spines["bottom"].set_color(T["grid"])
    ax.grid(axis="y", color=T["grid"], linewidth=0.7)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, labelsize=7, colors=T["muted"])
    return fig, ax


def _png(fig: Figure) -> bytes:
    buf = io.BytesIO()
    fig.tight_layout(pad=0.6)
    fig.savefig(buf, format="png", dpi=DPI, facecolor="white", metadata={"Software": None})
    return buf.getvalue()


def _run_axis(series: Sequence[MetricSummary]) -> tuple[list[int], list[str]]:
    """Runs on a categorical axis ('#id' + date), which stays readable for sparse histories."""
    pts = sorted({(rid, ts) for s in series for rid, ts, _ in s.points}, key=lambda p: p[1])
    same_day = len({ts.astimezone().date() for _, ts in pts}) <= 1
    labels = [f"#{rid}\n{ts.astimezone():%H:%M}" if same_day else f"#{rid}\n{ts.astimezone():%m-%d}"
              for rid, ts in pts]
    return [rid for rid, _ in pts], labels


def line_chart(series: Sequence[MetricSummary], names: Sequence[str], unit: str, *,
               references: Sequence[tuple[float, str]] = (), zero: bool = True, height: float = 2.4) -> bytes | None:
    # matplotlib draws glyphs left to right without shaping: Arabic labels are shaped and reordered first
    names, unit = [visual(n) for n in names], visual(unit)
    references = [(y, visual(label)) for y, label in references]
    series = [s for s in series if s.points]
    if not series:
        return None
    ids, labels = _run_axis(series)
    pos = {rid: i for i, rid in enumerate(ids)}
    fig, ax = _fig(height_in=height)
    for i, (s, name) in enumerate(zip(series, names)):
        xs = [pos[rid] for rid, _, _ in s.points]
        ys = [v for _, _, v in s.points]
        ax.plot(xs, ys, color=PAL[i % len(PAL)], linewidth=1.6, marker="o", markersize=4.2,
                markeredgecolor="white", markeredgewidth=1.0, label=name, zorder=3)
        ax.annotate(f"{ys[-1]:.3g}", (xs[-1], ys[-1]), xytext=(6, 0), textcoords="offset points", va="center",
                    fontsize=7, color=T["text"])
    for y, label in references:
        ax.axhline(y, color=T["reference"], linestyle=(0, (2, 2)), linewidth=0.8, zorder=2)
        ax.annotate(label, (1, y), xycoords=("axes fraction", "data"), xytext=(0, 3), textcoords="offset points",
                    ha="right", va="bottom", fontsize=6.5, color=T["muted"])
    ax.set_xticks(range(len(ids)), labels)
    ax.set_xlim(-0.4, len(ids) - 0.4 + (0.6 if len(ids) > 1 else 0.4))
    ax.set_ylabel(unit)
    if zero:
        ax.set_ylim(bottom=0)
    if len(series) >= 2:
        ax.legend(loc="upper left", bbox_to_anchor=(0, 1.18), ncol=len(series), frameon=False, fontsize=7,
                  handlelength=1.6)
    return _png(fig)


def grouped_bars(categories: Sequence[str], groups: dict[str, Sequence[float | None]], unit: str, *,
                 height: float = 2.4, horizontal: bool = False) -> bytes | None:
    if not categories or not any(v is not None for vals in groups.values() for v in vals):
        return None
    categories, unit = [visual(c) for c in categories], visual(unit)
    groups = {visual(k): v for k, v in groups.items()}
    fig, ax = _fig(height_in=height)
    n = len(groups)
    width = 0.8 / n
    for i, (name, vals) in enumerate(groups.items()):
        offs = [c + (i - (n - 1) / 2) * width for c in range(len(categories))]
        vals = [v if v is not None else 0 for v in vals]
        if horizontal:
            bars = ax.barh(offs, vals, height=width * 0.9, color=PAL[i % len(PAL)], label=name, zorder=3,
                           edgecolor="white", linewidth=1)
        else:
            bars = ax.bar(offs, vals, width=width * 0.9, color=PAL[i % len(PAL)], label=name, zorder=3,
                          edgecolor="white", linewidth=1)
        ax.bar_label(bars, labels=[f"{v:.3g}" if v else "" for v in vals], fontsize=6.5, color=T["text"],
                     padding=2)
    if horizontal:
        ax.set_yticks(range(len(categories)), categories)
        ax.invert_yaxis()
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", color=T["grid"], linewidth=0.7)
        ax.set_xlabel(unit)
    else:
        ax.set_xticks(range(len(categories)), categories)
        ax.set_ylabel(unit)
    if n >= 2:
        ax.legend(loc="upper left", bbox_to_anchor=(0, 1.18), ncol=n, frameon=False, fontsize=7, handlelength=1.2)
    return _png(fig)


VERDICT_COLOR = {"improved": STATUS["light"]["good"], "worse": STATUS["light"]["critical"]}


def change_chart(rows: Sequence[tuple[str, float, str]], *, height: float | None = None,
                 xlabel: str = "change in the better direction (%)") -> bytes | None:
    """Diverging bars: change in the *better* direction (%), coloured by statistical verdict.
    rows = (label, improvement_pct, verdict)."""
    rows = [r for r in rows if r[1] is not None]
    if not rows:
        return None
    fig, ax = _fig(height_in=height or max(1.6, 0.26 * len(rows) + 0.7))
    labels = [visual(r[0]) for r in rows]
    xlabel = visual(xlabel)
    vals = [r[1] for r in rows]
    colors = [VERDICT_COLOR.get(r[2], "#a7afbf") for r in rows]
    bars = ax.barh(range(len(rows)), vals, color=colors, height=0.6, zorder=3, edgecolor="white", linewidth=1)
    ax.bar_label(bars, labels=[f"{v:+.1f} %" for v in vals], fontsize=6.5, color=T["text"], padding=2)
    ax.axvline(0, color=T["muted"], linewidth=0.8)
    ax.set_yticks(range(len(rows)), labels)
    ax.invert_yaxis()
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", color=T["grid"], linewidth=0.7)
    ax.set_xlabel(xlabel, fontsize=7)
    lim = max(5.0, max(abs(v) for v in vals) * 1.25)
    ax.set_xlim(-lim, lim)
    return _png(fig)
