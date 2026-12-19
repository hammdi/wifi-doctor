from __future__ import annotations

from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...analysis.timeofday import compare_periods, period_of, split_runs
from ...i18n import t
from .. import data, theme, ui


def _value(run, info: data.MetricInfo):
    target = info.target
    if target == "@system_dns":
        target = run.context.dns_servers[0] if run.context.dns_servers else ""
    m = data.get(run, info.module, info.metric, target)
    return m.numeric if m is not None and m.available else None


def time_of_day_section(runs_ids: list[int]) -> None:
    """Daytime versus evening (M2), run-level statistics with small-sample caveats."""
    st.subheader(t("tod.title"))
    runs = data.all_runs(runs_ids)
    day, evening = split_runs(runs)
    if not day or not evening:
        st.info(t("tod.need_both", day=len(day), evening=len(evening)), icon="ℹ️")
        return
    comp = compare_periods(day, evening)
    st.caption(t("tod.intro", day=", ".join(f"#{i}" for i in comp.day_runs),
                 evening=", ".join(f"#{i}" for i in comp.evening_runs),
                 minp=f"{comp.min_possible_p:.3f}" if comp.min_possible_p else "—"))
    rows = []
    for r in comp.rows:
        def rng(vals):
            return f"{ui.fmt(min(vals))}–{ui.fmt(max(vals))}" if len(vals) > 1 else (ui.fmt(vals[0]) if vals else "—")
        rows.append({t("col.metric"): t(f"km.{r.spec.key}"),
                     t("col.day"): f"{ui.fmt(r.day_median, r.spec.unit)} ({rng(r.day_values)})",
                     t("col.evening"): f"{ui.fmt(r.evening_median, r.spec.unit)} ({rng(r.evening_values)})",
                     t("col.change"): ui.fmt(r.change, r.spec.unit),
                     t("tod.col.overlap"): "—" if r.overlap is None else t("word.yes") if r.overlap else t("word.no"),
                     "p": ui.fmt(r.p_value) if r.p_value is not None else "—",
                     t("col.verdict"): t(f"tod.verdict.{r.verdict.replace(' ', '_')}",
                                         direction=t(f"tod.dir.{r.direction}"))})
    ui.table(pd.DataFrame(rows))
    keys = [k for k in ("dl_apple", "ul_apple") if comp.row(k)]
    if keys:
        fig = go.Figure()
        for i, (period, attr) in enumerate((("col.day", "day"), ("col.evening", "evening"))):
            xs, ys, ids = [], [], []
            for k in keys:
                r = comp.row(k)
                for rid, v in getattr(r, attr):
                    xs.append(t(f"km.{k}"))
                    ys.append(v)
                    ids.append(rid)
            fig.add_box(x=xs, y=ys, name=t(period), marker_color=theme.series(i), boxpoints="all", pointpos=0,
                        jitter=0.3, customdata=ids, hovertemplate="#%{customdata}: %{y:.1f} Mbps<extra></extra>")
        theme.style(fig, y_title="Mbps", height=300)
        fig.update_layout(boxmode="group")
        fig.update_yaxes(rangemode="tozero")
        ui.chart(fig, None, key="tod_box")
    st.caption(t("tod.note"))


def render() -> None:
    ui.header(t("page.history"), t("hist.subtitle"))
    runs = data.runs_df()
    runs = runs[runs["modules"].apply(lambda m: m != ["wifi_privileged"])] if not runs.empty else runs
    if runs.empty:
        ui.empty_state(t("page.history"))
        return

    f1, f2, f3 = st.columns([2, 2, 3])
    lo, hi = runs["started"].min().date(), runs["started"].max().date()
    picked = f1.date_input(t("hist.dates"), value=(lo, hi), min_value=lo - timedelta(days=1),
                           max_value=hi + timedelta(days=1), key="hist_dates", format="YYYY-MM-DD")
    labels = sorted(runs["label"].unique())
    sel_labels = f2.multiselect(t("hist.labels"), labels, default=labels, key="hist_labels")
    info = f3.selectbox(t("col.metric"), data.CATALOG, format_func=lambda m: m.label, key="hist_metric",
                        help=t("hist.metric_help"))
    st.caption(f"ⓘ {info.label}: {info.help}")

    start, end = (picked if isinstance(picked, tuple) and len(picked) == 2 else (lo, hi))
    mask = (runs["started"].dt.date >= start) & (runs["started"].dt.date <= end) & runs["label"].isin(sel_labels)
    sel = runs[mask]
    h = data.history_df(info.module, info.metric, info.target)
    h = h[h["run_id"].isin(sel["run_id"])]
    if h.empty:
        st.info(t("hist.no_values"), icon="ℹ️")
    else:
        fig = go.Figure()
        groups = list(h.groupby("label", sort=False))
        for i, (label, g) in enumerate(groups):
            fig.add_scatter(x=g["started"], y=g["value"], mode="lines+markers", name=str(label),
                            line_color=theme.series(i if len(groups) <= 4 else 0), customdata=g[["run_id"]],
                            hovertemplate="%{y:.2f} " + info.unit + "<br>#%{customdata[0]}<extra>" + str(label)
                                          + "</extra>")
        theme.style(fig, y_title=info.unit, height=320, legend=1 < len(groups) <= 4)
        ui.chart(fig, h[["run_id", "started", "label", "value", "unit", "status"]], key="hist_chart")

    time_of_day_section(sel["run_id"].tolist())

    st.subheader(t("hist.compare_two"))
    opts = sel["run_id"].tolist()
    if len(opts) < 2:
        st.caption(t("hist.need_two"))
    else:
        lab = {r["run_id"]: data.run_label(r) for _, r in sel.iterrows()}
        c1, c2 = st.columns(2)
        a_id = c1.selectbox(t("hist.run_a"), opts, index=len(opts) - 1, format_func=lambda i: lab[i], key="hist_a")
        b_id = c2.selectbox(t("hist.run_b"), opts, index=0, format_func=lambda i: lab[i], key="hist_b")
        a, b = data.load_run(a_id), data.load_run(b_id)
        rows = []
        for info_ in data.CATALOG:
            va, vb = _value(a, info_), _value(b, info_)
            if va is None and vb is None:
                continue
            rows.append({t("col.metric"): info_.label, "A": ui.fmt(va, info_.unit), "B": ui.fmt(vb, info_.unit),
                         "B − A": ui.fmt(vb - va, info_.unit) if va is not None and vb is not None else "—",
                         t("hist.better_when"): t(f"better.{info_.better or 'none'}")})
        ui.table(pd.DataFrame(rows))
        st.caption(t("hist.single_caption"))

    st.subheader(t("hist.runs"))
    view = sel.assign(modules=sel["modules"].apply(lambda m: ", ".join(t(f"mod.{x}") for x in m)),
                      profile=sel["profile"].map(lambda v: t(f"app.profile.{v}") if v in ("quick", "full") else v),
                      period=sel["started"].map(lambda s: t(f"tod.period.{period_of(s)}")))
    view = view.rename(columns={"run_id": t("col.run"), "label": t("col.label"), "profile": t("col.profile"),
                                "started": t("col.started"), "duration_s": t("hist.duration"),
                                "modules": t("hist.modules"), "issues": t("hist.issues"), "period": t("col.period")})
    ui.table(view, column_config={t("col.started"): st.column_config.DatetimeColumn(format="YYYY-MM-DD HH:mm:ss"),
                                  t("hist.duration"): st.column_config.NumberColumn(format="%.0f")})
