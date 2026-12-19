"""Shared UI components. Presentation only: values come from stored measurements and
issues from the analysis engine. Every visible text goes through ``i18n.t``."""

from __future__ import annotations

from html import escape
from typing import Iterable

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ..analysis.recommendations import Solution, issue_text, review_note
from ..analysis.rules import evidence_text
from ..core.models import Issue, Measurement, RunResult, Severity, Status
from ..core.prefs import load_prefs
from ..explain import Explanation, explain
from ..i18n import get_lang, has, is_rtl, isolate, t
from ..i18n.tech import reason_text
from ..reporting.fmt import num
from . import data, theme

STATUS_ICON = {"measured": "◉", "estimated": "◎", "imported": "⇩", "unavailable": "○", "user-provided": "◆"}
SEV_ICON = {Severity.CRITICAL: "🔴", Severity.HIGH: "🟠", Severity.MEDIUM: "🟡", Severity.LOW: "🔵",
            Severity.INFO: "⚪"}
STATE_ICON = {"confirmed": "✔", "suspected": "?", "under_review": "🔎"}
RATING_KIND = {"good": "good", "acceptable": "info", "concerning": "warning", "unknown": "neutral"}
SHOW_SSID_KEY = "show_ssid"


def unit_text(unit: str | None) -> str:
    """Countable units (devices, networks…) are words and are translated; physical units stay as is."""
    unit = unit or ""
    return t(f"unit.{unit}") if unit and has(f"unit.{unit}") else unit


def ltr(text: str) -> str:
    """Keep a value with its unit and sign together in the Arabic (right-to-left) layout."""
    return isolate(text) if is_rtl() else text


def fmt(value, unit: str = "") -> str:
    if value is None:
        return "—"
    return ltr(f"{num(value)} {unit_text(unit)}".strip())


def fmt_delta(diff: float, unit: str = "") -> str:
    """Signed change with the precision of the displayed value (not 3 significant figures)."""
    sign = "+" if diff > 0 else "-"
    return ltr(f"{sign}{num(abs(diff))} {unit_text(unit)}".strip())


# raw column names of the chart data frames → translated headers
RAW_COLUMNS = {"label": "col.label", "started": "col.started", "status": "col.status", "target": "col.target",
               "value": "col.value", "series": "col.series", "unit": "col.unit", "run_id": "col.run",
               "profile": "col.profile", "module": "col.module", "metric": "col.metric", "period": "col.period",
               "round": "col.round", "rounds": "col.rounds", "sample": "col.sample", "samples": "col.samples",
               "phase": "col.phase", "group": "col.group", "resolver": "col.resolver"}


def localize_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Chart data shown as a table: translate raw headers and coded values (status, profile, unit)."""
    out = df.copy()
    if "status" in out.columns:
        out["status"] = out["status"].map(lambda v: prov(str(v)) if has(f"prov.{v}") else v)
    if "profile" in out.columns:
        out["profile"] = out["profile"].map(lambda v: t(f"app.profile.{v}") if has(f"app.profile.{v}") else v)
    if "unit" in out.columns:
        out["unit"] = out["unit"].map(lambda v: unit_text(v) if isinstance(v, str) else v)
    for col in out.columns:
        if out[col].dtype == object:
            out[col] = out[col].map(lambda v: _unit_suffix(v) if isinstance(v, str) else v)
    return out.rename(columns={c: t(k) for c, k in RAW_COLUMNS.items() if c in out.columns})


def _unit_suffix(v: str) -> str:
    """'4 devices' → '4 أجهزة' (values pre-formatted with a countable unit)."""
    head, _, tail = v.rpartition(" ")
    return f"{head} {unit_text(tail)}" if head and has(f"unit.{tail}") else v


def prov(status: str) -> str:
    """'◉ measured' in the active language."""
    return f"{STATUS_ICON.get(status, '○')} {t(f'prov.{status}')}"


def chip(text: str, color: str | None = None) -> str:
    dot = f'<span class="wd-dot" style="background:{color}"></span>' if color else ""
    return f'<span class="wd-chip">{dot}{escape(text)}</span>'


def header(title: str, subtitle: str = "") -> None:
    """Page title with status chips (latest run, read-only) on the opposite side."""
    left, right = st.columns([3, 2], vertical_alignment="top")
    with left:
        st.title(title)
        if subtitle:
            st.markdown(f'<div class="wd-sub">{escape(subtitle)}</div>', unsafe_allow_html=True)
    latest = data.latest_run_meta()
    chips = []
    if latest:
        chips.append(chip(t("ui.last_run", id=latest["run_id"], date=f"{latest['started']:%Y-%m-%d %H:%M}"),
                          theme.status_color("good")))
    else:
        chips.append(chip(t("ui.no_run"), theme.status_color("neutral")))
    chips.append(chip(t("ui.read_only"), theme.status_color("info")))
    right.markdown(f'<div class="wd-chips">{"".join(chips)}</div>', unsafe_allow_html=True)


def status_text(m: Measurement | None, provenance: str | None = None) -> str:
    if m is None:
        return f"{prov('unavailable')} · {t('reason.not_measured')}"
    s = prov(provenance or str(m.status))
    if m.status == Status.UNAVAILABLE:
        return f"{s} · {reason_text(m.detail)}"
    bits = [s]
    if m.n:
        bits.append(f"n={m.n}")
    if m.source:
        bits.append(m.source)
    return " · ".join(bits)


def beginner() -> bool:
    return load_prefs().detail_level == "beginner"


def explanation_for(topic: str, m: Measurement | None, *, runs: int = 1, context: dict | None = None) -> Explanation:
    prefs = load_prefs()
    if m is None or not m.available or m.numeric is None:
        return explain(topic, None, status="unavailable", prefs=prefs,
                       reason=reason_text(m.detail if m is not None else None))
    return explain(topic, float(m.numeric), status=str(m.status), runs=runs, prefs=prefs, context=context)


def explain_body(e: Explanation, *, full: bool | None = None) -> None:
    """The 14 answers (beginner view: the essentials; technical view: everything)."""
    full = (not beginner()) if full is None else full
    color = theme.status_color(RATING_KIND[e.rating])
    st.markdown(f'<div class="wd-card"><h4>{escape(e.title)} — {escape(e.value_text)}</h4>'
                f'<p><span class="wd-tag" style="color:{color}">{escape(e.rating_label)}</span> '
                f'{escape(e.meaning)}</p><p class="wd-meta">{escape(t("ex.q.confidence"))}: '
                f'{escape(e.confidence_text)}</p></div>', unsafe_allow_html=True)
    essentials = {"what", "why", "impact", "next", "avoid", "verify"}
    for key, q, a in e.items():
        if key in ("meaning", "rating", "confidence"):
            continue
        if full or key in essentials:
            st.markdown(f"**{q}** {a}")
    st.caption(t("ex.thresholds_note"))


def kpi(container, label: str, m: Measurement | None, *, help: str | None = None, unit: str | None = None,
        value_override: str | None = None, previous: float | None = None, better: str = "",
        trend: list[float] | None = None, topic: str | None = None, context: dict | None = None,
        provenance: str | None = None) -> None:
    """A stat tile that always shows the provenance of its value; optionally the change versus the
    previous run, a sparkline, and a '?' popover answering the 14 questions about the metric."""
    with container:
        e = explanation_for(topic, m, context=context) if topic else None
        if m is None or not m.available:
            st.metric(label, "—", help=help, border=True)
            st.caption(status_text(m))
        else:
            u = unit if unit is not None else m.unit
            val = value_override or fmt(m.value if not isinstance(m.value, float) else m.numeric, u)
            delta, color, arrow = None, "off", "auto"
            if previous is not None and m.numeric is not None:
                diff = m.numeric - previous
                if abs(diff) < 1e-9 or float(num(abs(diff))) == 0:
                    delta, arrow = t("ui.no_change"), "off"
                else:
                    # the arrow and colour are set explicitly: in Arabic the text starts with an
                    # isolate character, so Streamlit cannot read the sign from it
                    delta, arrow = fmt_delta(diff, u), ("down" if diff < 0 else "up")
                    good = {"higher": diff > 0, "lower": diff < 0}.get(better)
                    neg_text = delta.startswith("-")
                    color = "off" if good is None else ("normal" if good != neg_text else "inverse")
            kw = {"chart_data": trend, "chart_type": "line"} if trend and len(trend) >= 2 else {}
            st.metric(label, val, delta=delta, delta_color=color, delta_arrow=arrow, help=help, border=True,
                      delta_description=t("ui.vs_previous") if delta else None, **kw)
            line = status_text(m, provenance)
            if e is not None:
                line = f"{e.rating_label} · {line}"
            st.caption(line)
        if e is not None:
            with st.popover(t("ui.explain"), icon=":material/help:", width="stretch"):
                explain_body(e)


def unavailable(m: Measurement | None, what: str) -> None:
    st.info(t("ui.unavailable_box", what=what, reason=reason_text(m.detail if m is not None else None)), icon="ℹ️")


def table(df: pd.DataFrame, *, column_config: dict | None = None, **kwargs) -> None:
    """Readable numbers (2 decimals, 1 from 100). In Arabic the table is an HTML table so that
    columns, headers and cells follow the right-to-left layout."""
    if is_rtl():
        show = df.copy()
        for col in show.columns:
            if pd.api.types.is_float_dtype(show[col]):
                show[col] = show[col].map(lambda v: "—" if pd.isna(v) else num(v))
            elif pd.api.types.is_datetime64_any_dtype(show[col]):
                show[col] = show[col].map(lambda v: "—" if pd.isna(v) else f"{v:%Y-%m-%d %H:%M}")
        show = show.astype(object).where(show.notna(), "—")
        html = show.to_html(index=False, escape=True, classes="wd-table", border=0)
        st.markdown(f'<div class="wd-table-wrap" dir="rtl">{html}</div>', unsafe_allow_html=True)
        return
    cfg = dict(column_config or {})
    for col in df.columns:
        if col in cfg or not pd.api.types.is_float_dtype(df[col]):
            continue
        big = df[col].abs().max(skipna=True)
        cfg[col] = st.column_config.NumberColumn(format="%.1f" if pd.notna(big) and big >= 100 else "%.2f")
    kwargs.setdefault("hide_index", True)
    kwargs.setdefault("width", "stretch")
    st.dataframe(df, column_config=cfg, **kwargs)


def chart(fig: go.Figure, rows: pd.DataFrame | None = None, *, key: str) -> None:
    # numeric dates only: Plotly would otherwise print English month names in every language
    if fig.layout.xaxis.type == "date" or any(pd.api.types.is_datetime64_any_dtype(pd.Series(tr.x))
                                              for tr in fig.data if getattr(tr, "x", None) is not None):
        fig.update_xaxes(tickformat="%m-%d %H:%M", hoverformat="%Y-%m-%d %H:%M")
    if is_rtl():
        fig.update_layout(legend=dict(xanchor="right", x=1))
    st.plotly_chart(fig, width="stretch", theme=None, key=key,
                    config={"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]})
    if rows is not None:
        with st.expander(t("ui.data_table"), expanded=False):
            table(localize_rows(rows))


def severity_label(sev: Severity) -> str:
    return f"{SEV_ICON[Severity(sev)]} {t(f'sev.{int(sev)}')}"


def issue_state(issue: Issue, runs: int = 1, seen: int = 1) -> str:
    from ..analysis.recommendations import RETIRED, is_confirmed
    if issue.code in RETIRED:
        return "under_review"
    return "confirmed" if is_confirmed(issue, seen / runs if runs else 0, runs) else "suspected"


def issue_card(issue: Issue, *, expanded: bool = False, state: str | None = None) -> None:
    state = state or ("under_review" if review_note(issue.code) else "suspected")
    title = issue_text(issue, "title")
    head = (f"{severity_label(issue.severity)} · {title} — {STATE_ICON[state]} {t(f'state.{state}')} · "
            f"{t('ui.confidence_in_cause', conf=t(f'conf.{issue.confidence}'))}")
    with st.expander(head, expanded=expanded):
        if issue.evidence:
            st.markdown(f"**{t('ui.evidence')}**")
            table(pd.DataFrame([{t("col.fact"): evidence_text(e), t("col.value"): fmt(e.value, e.unit)
                                 if isinstance(e.value, (int, float)) else str(e.value),
                                 t("col.status"): prov(str(e.status))} for e in issue.evidence]))
        st.markdown(f"**{t('ui.cause_hypothesis', conf=t(f'conf.{issue.confidence}'))}** {issue_text(issue, 'cause')}")
        st.markdown(f"**{t('field.action')}** {issue_text(issue, 'action')}")
        st.markdown(f"**{t('field.benefit')}** {issue_text(issue, 'benefit')}")
        verify = issue_text(issue, "verify")
        if verify:
            st.markdown(f"**{t('field.verify')}** {verify}")
        if review_note(issue.code):
            st.warning(review_note(issue.code), icon="🔎")
        st.caption(t("ui.never_applies"))


RISK_KIND = {"none": "good", "low": "good", "medium": "warning", "high": "critical", "unknown": "neutral"}


def solution_card(s: Solution) -> None:
    """One prioritised solution: what to do, who acts, risk and how to undo it."""
    risk_c = theme.status_color(RISK_KIND.get(s.risk, "neutral"))
    note = review_note(s.issue.code)
    st.markdown(
        f'<div class="wd-card"><h4>{s.priority}. {escape(s.text("title"))}</h4>'
        f'<p class="wd-meta">{escape(t("ui.where"))}: {escape(s.text("layer"))} · {escape(t("ui.who_acts"))}: '
        f'{escape(s.text("who"))} · <span class="wd-tag" style="color:{risk_c}">'
        f'{escape(t("ui.risk"))}: {escape(t(f"risk.{s.risk}"))}</span>'
        f'{" · " + escape(t("state.under_review")) if note else ""}</p>'
        f'<p>{escape(s.text("impact"))}</p></div>', unsafe_allow_html=True)
    with st.expander(t("ui.action_rollback"), expanded=False):
        st.markdown(f"**{t('field.prereq')}** {s.text('prereq')}")
        st.markdown(f"**{t('field.steps')}** {s.text('steps')}")
        st.markdown(f"**{t('field.rollback')}** {s.text('rollback')}")
        st.markdown(f"**{t('field.benefit')}** {s.text('benefit')}")
        verify = s.text("verify")
        if verify:
            st.markdown(f"**{t('field.verify')}** {verify}")
        if note:
            st.caption(note)


def issues_for(run: RunResult, prefixes: Iterable[str]) -> list[Issue]:
    pre = tuple(prefixes)
    return [i for i in run.issues if i.code.startswith(pre)]


def ssid_text(ssid: str | None) -> str:
    if not ssid:
        return "—"
    if st.session_state.get(SHOW_SSID_KEY, False):
        return ssid
    return t("ui.ssid_hidden")


def empty_state(page: str) -> None:
    st.info(t("ui.empty", page=page), icon="📭")


def run_picker(module: str | None, key: str) -> RunResult | None:
    """Select a run containing `module`; defaults to the most recent one."""
    ids = data.run_ids_with(module) if module else []
    runs = data.runs_df()
    if module:
        runs = runs[runs["run_id"].isin(ids)]
    else:
        runs = runs[runs["modules"].apply(lambda m: m != ["wifi_privileged"])]
    if runs.empty:
        return None
    options = runs["run_id"].tolist()
    labels = {r["run_id"]: data.run_label(r) for _, r in runs.iterrows()}
    rid = st.selectbox(t("ui.run_picker"), options, format_func=lambda i: labels[i], key=key,
                       help=t("ui.run_picker_help"))
    return data.load_run(rid)


def run_meta(run: RunResult) -> None:
    st.caption(t("ui.run_meta", id=run.run_id, date=f"{run.started_at.astimezone():%Y-%m-%d %H:%M:%S %Z}",
                 label=run.label, profile=run.profile, iface=run.context.interface or "—",
                 network=ssid_text(run.context.ssid)))


def provenance_legend() -> None:
    st.caption(t("ui.provenance_legend"))


def lang() -> str:
    return get_lang()
