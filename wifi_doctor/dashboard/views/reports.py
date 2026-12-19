"""Reports: generate analytical PDF reports (French, English or Arabic), browse and regenerate
previous ones, track key figures over time and compare two diagnostic periods.

PDF building lives in ``wifi_doctor.reporting`` (no Streamlit); this page only collects the
choices and shows the results. Reports are written to the local ``reports/pdf`` folder and
never uploaded anywhere.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...i18n import LANGS, NAMES, get_lang, t
from ...reporting.analytics import NoData, ReportSpec
from .. import data, theme, ui
from .experiments import VERDICTS, comparison_table, verdict

TRACKED = {"dl_apple": ("Mbps", "higher"), "ul_apple": ("Mbps", "higher"), "rtt_inet": ("ms", "lower"),
           "jit_inet": ("ms", "lower"), "dns_sys_u": ("ms", "lower"), "rssi": ("dBm", "higher")}
VERDICT_KIND = {"improved": "good", "worse": "critical"}
PERIOD_MODES = ["dates", "label", "runs"]


def _runs() -> pd.DataFrame:
    runs = data.runs_df()
    if runs.empty:
        return runs
    return runs[runs["modules"].apply(lambda m: m != ["wifi_privileged"])]


def _date_range(col, title: str, runs: pd.DataFrame, key: str, default: tuple[date, date] | None = None):
    lo, hi = runs["started"].min().date(), runs["started"].max().date()
    val = col.date_input(title, value=default or (lo, hi), min_value=lo, max_value=hi, key=key,
                         format="YYYY-MM-DD", help=t("rep.dates_help"))
    if isinstance(val, (tuple, list)):
        return (val[0], val[1]) if len(val) == 2 else (val[0], val[0]) if val else (lo, hi)
    return val, val


def _select_runs(col, runs: pd.DataFrame, key: str, default: str = "dates") -> tuple[list[int], str]:
    """Pick a set of runs by date range, label or explicit ids. Returns (ids, description)."""
    mode = col.segmented_control(t("rep.select_by"), PERIOD_MODES, default=default, key=f"{key}_mode",
                                 format_func=lambda k: t(f"rep.mode.{k}")) or default
    if mode == "dates":
        start, end = _date_range(col, t("rep.period"), runs, f"{key}_dates")
        ids = [i for i in data.run_ids_in_period(start, end) if i in set(runs["run_id"])]
        return ids, f"{start:%Y-%m-%d} → {end:%Y-%m-%d}" if start != end else f"{start:%Y-%m-%d}"
    if mode == "label":
        labels = sorted(runs["label"].unique())
        lab = col.selectbox(t("col.label"), labels, key=f"{key}_label")
        return runs[runs["label"] == lab]["run_id"].tolist(), f"“{lab}”"
    names = {r["run_id"]: data.run_label(r) for _, r in runs.iterrows()}
    ids = col.multiselect(t("rep.mode.runs"), list(names), format_func=lambda i: names[i], key=f"{key}_ids")
    return sorted(ids), ", ".join(f"#{i}" for i in sorted(ids))


def _download(row_or_saved, key: str) -> None:
    file_name = row_or_saved["file_name"] if isinstance(row_or_saved, (dict, pd.Series)) else row_or_saved.path.name
    pdf = data.report_bytes(file_name)
    if pdf is None:
        st.error(t("rep.missing_file", file=file_name))
        return
    st.download_button(t("rep.download"), pdf, file_name=file_name, mime="application/pdf", type="primary",
                       icon=":material/download:", key=key)


def _lang_picker(col, key: str) -> str:
    cur = get_lang()
    return col.selectbox(t("rep.pdf_lang"), list(LANGS), index=list(LANGS).index(cur), key=key,
                         format_func=lambda k: NAMES[k], help=t("rep.pdf_lang_help"))


# --- tabs ----------------------------------------------------------------------------------------

def _generate_tab(runs: pd.DataFrame) -> None:
    st.markdown(t("rep.gen_intro"))
    left, right = st.columns(2)
    with left:
        st.markdown(f"**{t('rep.step_period')}**")
        ids, desc = _select_runs(left, runs, "rep_gen")
        left.caption(t("rep.n_selected", n=len(ids)) if ids else t("rep.none_selected"))
        title = left.text_input(t("rep.title"), value="", max_chars=80, key="rep_title",
                                placeholder=t("pdf.default_title"))
        lang = _lang_picker(left, "rep_lang")
    with right:
        st.markdown(f"**{t('rep.step_compare')}**")
        compare = right.toggle(t("rep.include_compare"), key="rep_cmp", help=t("rep.include_compare_help"))
        base_ids, after_ids = [], []
        if compare:
            names = {r["run_id"]: data.run_label(r) for _, r in runs.iterrows() if r["run_id"] in set(ids)}
            base_ids = right.multiselect(t("rep.base_runs"), list(names), format_func=lambda i: names[i],
                                         key="rep_base")
            after_ids = right.multiselect(t("rep.after_runs"), [i for i in names if i not in base_ids],
                                          format_func=lambda i: names[i], key="rep_after")
            right.caption(t("rep.compare_caption"))
        st.markdown(f"**{t('rep.step_privacy')}**")
        show_ssid = right.checkbox(t("rep.show_ssid"), value=False, key="rep_ssid", help=t("rep.show_ssid_help"))

    if st.button(t("rep.generate"), type="primary", icon=":material/picture_as_pdf:", disabled=not ids, key="rep_go"):
        if compare and (not base_ids or not after_ids):
            st.error(t("rep.need_groups"))
            return
        # the period description is written in the dashboard language: keep it only if the PDF uses the same one
        spec = ReportSpec(run_ids=ids, title=title.strip(), period_label=desc if lang == get_lang() else "",
                          baseline_ids=base_ids,
                          after_ids=after_ids, show_ssid=show_ssid, lang=lang)
        with st.spinner(t("rep.building")):
            try:
                saved = data.generate_report(spec)
            except NoData:
                st.warning(t("rep.nothing"), icon="📭")
                return
            except Exception as e:  # keep the page alive
                st.error(t("rep.failed", error=f"{type(e).__name__}: {e}"))
                return
        st.session_state["rep_last"] = {"report_no": saved.report_no, "file_name": saved.path.name,
                                        "pages": saved.pages, "kb": round(saved.size_bytes / 1024)}
    last = st.session_state.get("rep_last")
    if last:
        st.success(t("rep.saved", no=last["report_no"], pages=last["pages"], kb=last["kb"]), icon="✅")
        _download(last, key="rep_last_dl")


def _history_tab(reports: pd.DataFrame) -> None:
    if reports.empty:
        st.info(t("rep.no_report"), icon="📭")
        return
    view = reports[["report_no", "title", "created", "period", "runs", "health", "lang", "dl_apple", "ul_apple",
                    "rtt_inet", "pages", "size_kb", "regenerated_from"]].copy()
    view["lang"] = view["lang"].map(lambda k: NAMES.get(k, k))
    view["title"] = view["title"].map(lambda s: s if s and s != "Network Analysis Report" else t("pdf.default_title"))
    view["regenerated_from"] = view["regenerated_from"].map(
        lambda r: reports.set_index("id")["report_no"].get(int(r), "—") if pd.notna(r) else "—")
    view = view.rename(columns={k: t(f"rep.col.{k}") for k in view.columns})
    ui.table(view, column_config={t("rep.col.created"): st.column_config.DatetimeColumn(format="YYYY-MM-DD HH:mm")})
    st.caption(t("rep.never_overwritten"))
    pick = st.selectbox(t("rep.report"), reports["id"].tolist(), key="rep_pick",
                        format_func=lambda i: " · ".join(str(x) for x in reports.set_index("id").loc[
                            i, ["report_no", "period"]]))
    row = reports.set_index("id").loc[pick]
    c1, c2, _ = st.columns([1, 1, 3])
    with c1:
        _download(row, key=f"rep_dl_{pick}")
    if c2.button(t("rep.regenerate"), icon=":material/refresh:", key="rep_regen", help=t("rep.regenerate_help")):
        with st.spinner(t("rep.regenerating")):
            try:
                saved = data.regenerate_report(int(pick))
            except NoData:
                st.warning(t("rep.nothing"), icon="📭")
                return
        st.toast(t("rep.regenerated", no=saved.report_no), icon="✅")
        st.rerun()


def _track_tab(reports: pd.DataFrame) -> None:
    if len(reports) < 1:
        st.info(t("rep.track_empty"), icon="📭")
        return
    key = st.segmented_control(t("col.metric"), list(TRACKED), default="dl_apple", key="rep_track_metric",
                               format_func=lambda k: t(f"km.{k}")) or "dl_apple"
    unit, better = TRACKED[key]
    df = reports[["report_no", "created", "period", "runs", key]].dropna(subset=[key]).sort_values("created")
    if df.empty:
        st.caption(t("rep.track_none"))
        return
    fig = go.Figure(go.Scatter(x=df["report_no"], y=df[key], mode="lines+markers+text", line_color=theme.series(0),
                               text=[ui.fmt(v, unit) for v in df[key]], textposition="top center",
                               customdata=df[["period", "runs"]],
                               hovertemplate="%{x}<br>%{y:.3g} " + unit + "<br>%{customdata[0]} · %{customdata[1]}"
                                             "<extra></extra>"))
    theme.style(fig, y_title=unit, x_title=t("rep.track_axis"), height=320, legend=False)
    fig.update_traces(cliponaxis=False)
    fig.update_layout(margin=dict(t=30))
    if key != "rssi":
        fig.update_yaxes(range=[0, float(df[key].max()) * 1.2 or 1])
    ui.chart(fig, df, key="rep_track")
    st.caption(t("rep.track_caption", better=t(f"better.{better}")))

    if len(reports) >= 2:
        st.markdown(f"**{t('rep.side_by_side')}**")
        c1, c2 = st.columns(2)
        ids = reports.sort_values("created")["id"].tolist()
        label = lambda i: reports.set_index("id").loc[i, "report_no"]  # noqa: E731
        a = c1.selectbox(t("rep.earlier"), ids, index=0, format_func=label, key="rep_track_a")
        b = c2.selectbox(t("rep.later"), ids, index=len(ids) - 1, format_func=label, key="rep_track_b")
        ra, rb = reports.set_index("id").loc[a, "summary"], reports.set_index("id").loc[b, "summary"]
        rows = []
        for k, (u, bt) in TRACKED.items():
            va, vb = ra.get(k), rb.get(k)
            if va is None and vb is None:
                continue
            d = vb - va if va is not None and vb is not None else None
            trend = "—" if d is None or abs(d) < 1e-9 else t("tod.dir.better") if (d > 0) == (bt == "higher") \
                else t("tod.dir.worse")
            rows.append({t("col.metric"): t(f"km.{k}"), label(a): ui.fmt(va, u), label(b): ui.fmt(vb, u),
                         t("col.change"): ui.fmt(d, u), t("rep.direction"): trend})
        ui.table(pd.DataFrame(rows))


def _compare_tab(runs: pd.DataFrame) -> None:
    st.markdown(t("rep.cmp_intro"))
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(f"**{t('rep.period_a')}**")
        a_ids, a_desc = _select_runs(c1, runs, "rep_pa", default="runs")
    with c2:
        st.markdown(f"**{t('rep.period_b')}**")
        b_ids, b_desc = _select_runs(c2, runs, "rep_pb", default="runs")
    if not a_ids or not b_ids:
        st.caption(t("rep.select_both"))
        return
    if set(a_ids) & set(b_ids):
        st.warning(t("exp.overlap"), icon="⚠️")
        return
    comps = data.compare(a_ids, b_ids)
    if not comps:
        st.info(t("exp.no_common"), icon="ℹ️")
        return
    counts = pd.Series([c.verdict for c in comps]).value_counts()
    cols = st.columns(5)
    for col, v in zip(cols, VERDICTS):
        col.metric(verdict(v), int(counts.get(v, 0)), border=True)
    rows = []
    for c in comps:
        imp = None if c.change_pct is None else c.change_pct * (1 if c.better == "higher" else -1)
        rows.append({"metric": t(f"spec.{c.module}.{c.metric}"), "imp": imp, "v": c.verdict})
    chart_df = pd.DataFrame(rows).dropna(subset=["imp"]).iloc[::-1]
    if not chart_df.empty:
        colors = [theme.status_color(VERDICT_KIND.get(v, "neutral")) for v in chart_df["v"]]
        fig = go.Figure(go.Bar(x=chart_df["imp"], y=chart_df["metric"], orientation="h", marker_color=colors,
                               marker_line_width=0, customdata=[[verdict(v)] for v in chart_df["v"]],
                               text=[f"{v:+.1f} %" for v in chart_df["imp"]], textposition="outside",
                               hovertemplate="%{y}<br>%{x:+.1f} %<br>%{customdata[0]}<extra></extra>"))
        lim = max(5.0, chart_df["imp"].abs().max() * 1.3)
        theme.style(fig, x_title=t("rep.cmp_axis"), height=max(260, 26 * len(chart_df) + 90), legend=False)
        fig.update_xaxes(range=[-lim, lim], zeroline=True, zerolinecolor=theme.tokens()["reference"])
        ui.chart(fig, None, key="rep_cmp_chart")
    ui.table(comparison_table(comps))
    if counts.get("insufficient data", 0):
        st.caption(t("exp.insufficient_note"))
    lang = _lang_picker(st, "rep_cmp_lang")
    if st.button(t("rep.cmp_pdf"), icon=":material/picture_as_pdf:", key="rep_cmp_pdf"):
        spec = ReportSpec(run_ids=sorted(set(a_ids) | set(b_ids)), title="",
                          period_label=f"A: {a_desc} · B: {b_desc}" if lang == get_lang() else "", baseline_ids=a_ids, after_ids=b_ids, lang=lang)
        with st.spinner(t("rep.building")):
            try:
                saved = data.generate_report(spec)
            except NoData:
                st.warning(t("rep.nothing"), icon="📭")
                return
        st.success(t("rep.saved", no=saved.report_no, pages=saved.pages, kb=round(saved.size_bytes / 1024)), icon="✅")
        _download({"file_name": saved.path.name}, key="rep_cmp_dl")


def render() -> None:
    ui.header(t("page.reports"), t("rep.subtitle"))
    runs = _runs()
    reports = data.reports_df()
    if runs.empty:
        ui.empty_state(t("page.reports"))
        return
    c = st.columns(4)
    c[0].metric(t("rep.k.reports"), len(reports), border=True)
    c[1].metric(t("rep.k.runs"), len(runs), border=True)
    c[2].metric(t("rep.k.first"), f"{runs['started'].min():%Y-%m-%d}", border=True)
    c[3].metric(t("rep.k.latest"), f"{runs['started'].max():%Y-%m-%d %H:%M}", border=True)
    gen, hist, track, comp = st.tabs([t("rep.tab.generate"), t("rep.tab.history"), t("rep.tab.track"),
                                      t("rep.tab.compare")])
    with gen:
        _generate_tab(runs)
    with hist:
        _history_tab(reports)
    with track:
        _track_tab(reports)
    with comp:
        _compare_tab(runs)
    st.caption(t("rep.footer"))
