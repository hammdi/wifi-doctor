from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...i18n import t
from .. import data, theme, ui


def _val(m):
    return m.numeric if m is not None and m.available else None


def _targets_table(run) -> pd.DataFrame:
    rows = []
    targets = [("gateway", "gateway", t("target.gateway"))]
    if run.module("latency"):
        targets += [("latency", x, x) for x in run.module("latency").targets("rtt_median_ms")]
    for module, target, name in targets:
        g = lambda m: data.get(run, module, m, target)  # noqa: E731
        med = g("rtt_median_ms")
        rows.append({t("col.target"): name, t("lat.col.median"): _val(med), t("lat.col.p95"): _val(g("rtt_p95_ms")),
                     t("lat.col.jitter"): _val(g("jitter_ms")), t("lat.col.loss"): _val(g("loss_pct")),
                     t("col.samples"): med.n if med is not None else None, t("col.status"): ui.status_text(med)})
    return pd.DataFrame(rows)


def render() -> None:
    ui.header(t("page.latency"), t("lat.subtitle"))
    run = ui.run_picker(None, key="lat_run")
    if run is None:
        ui.empty_state(t("page.latency"))
        return
    ui.run_meta(run)
    c = st.columns(4)
    ui.kpi(c[0], t("km.rtt_gw"), data.get(run, "gateway", "rtt_median_ms", "gateway"), topic="rtt_gw")
    ui.kpi(c[1], t("km.rtt_inet"), data.get(run, "latency", "rtt_median_ms", "1.1.1.1"), topic="rtt_inet")
    ui.kpi(c[2], t("km.jit_inet"), data.get(run, "latency", "jitter_ms", "1.1.1.1"), topic="jitter")
    ui.kpi(c[3], t("km.queue_dl"), data.get(run, "speed", "network_increase_dl_ms"), topic="loaded_latency")

    st.subheader(t("lat.idle"))
    if run.module("gateway") is None and run.module("latency") is None:
        st.info(t("lat.no_modules"), icon="ℹ️")
    else:
        ui.table(_targets_table(run))
        st.caption(t("lat.idle_caption"))
        series = []
        gw = data.get(run, "gateway", "rtt_median_ms", "gateway")
        inet = data.get(run, "latency", "rtt_median_ms", "1.1.1.1")
        for name, m in ((t("target.gateway"), gw), ("1.1.1.1", inet)):
            if m is not None and m.samples:
                series.append((name, m.samples))
        if series:
            fig = go.Figure()
            for i, (name, s) in enumerate(series):
                fig.add_scatter(x=list(range(1, len(s) + 1)), y=s, mode="lines", name=name, line_color=theme.series(i),
                                hovertemplate="%{x}: %{y:.2f} ms<extra>" + name + "</extra>")
            theme.style(fig, y_title=t("lat.rtt_ms"), x_title=t("lat.sample_axis"), height=280)
            fig.update_yaxes(rangemode="tozero")
            table = pd.DataFrame([{t("col.target"): n, t("col.sample"): i + 1, "ms": v}
                                  for n, s in series for i, v in enumerate(s)])
            ui.chart(fig, table, key="lat_seq")

    st.subheader(t("lat.idle_loaded"))
    sp = run.module("speed")
    if sp is None:
        st.info(t("lat.no_speed"), icon="ℹ️")
    else:
        rows = []
        phases = (("idle", "idle_rtt_ms"), ("during_dl", "loaded_dl_rtt_ms"), ("during_ul", "loaded_ul_rtt_ms"))
        for target in ("gateway", "internet"):
            for phase, metric in phases:
                m = sp.get(metric, target)
                rows.append({"target": t(f"target.{target}"), "phase": t(f"word.{phase}"), "median_ms": _val(m),
                             "n": m.n if m else None, "status": ui.status_text(m)})
        df = pd.DataFrame(rows)
        fig = go.Figure()
        for i, (phase, _) in enumerate(phases):
            g = df[df["phase"] == t(f"word.{phase}")]
            fig.add_bar(x=g["target"], y=g["median_ms"], name=t(f"word.{phase}"), marker_color=theme.series(i),
                        hovertemplate="%{x}: %{y:.2f} ms<extra>" + t(f"word.{phase}") + "</extra>")
        theme.style(fig, y_title=t("lat.median_rtt"), height=300)
        fig.update_layout(barmode="group")
        ui.chart(fig, df.rename(columns={"target": t("col.target"), "phase": t("col.phase"),
                                         "median_ms": t("lat.median_rtt"), "status": t("col.status")}), key="lat_load")

        st.subheader(t("lat.icmp_vs_app"))
        left, right = st.columns(2)
        with left:
            st.markdown(f"**{t('lat.icmp_title')}**")
            loss = [{t("col.target"): t(f"target.{x}"), t("lat.col.loss_dl"): _val(sp.get("loaded_dl_loss_pct", x)),
                     t("lat.col.loss_ul"): _val(sp.get("loaded_ul_loss_pct", x))} for x in ("gateway", "internet")]
            ui.table(pd.DataFrame(loss))
            st.caption(t("lat.icmp_caption"))
        with right:
            st.markdown(f"**{t('lat.app_title')}**")
            app = [{t("col.indicator"): t(f"m.speed.{m}"), t("col.value"): ui.fmt(_val(sp.get(m)), u)}
                   for m, u in (("new_conn_increase_dl_ms", "ms"), ("new_conn_increase_ul_ms", "ms"),
                                ("nq_loaded_dl_rtt_ms", "ms"), ("nq_loaded_ul_rtt_ms", "ms"),
                                ("dl_responsiveness_rpm", "RPM"), ("ul_responsiveness_rpm", "RPM"))]
            ui.table(pd.DataFrame(app))
            st.caption(t("lat.app_caption"))
        st.warning(t("lat.icmp_rule"), icon="🔬")
        for i in ui.issues_for(run, ("load.",)):
            ui.issue_card(i)

    st.subheader(t("ui.history"))
    fig, frames = go.Figure(), []
    for i, (module, target, name) in enumerate((("gateway", "gateway", t("target.gateway")),
                                                ("latency", "1.1.1.1", "1.1.1.1"))):
        df = data.history_df(module, "rtt_median_ms", target)
        if df.empty:
            continue
        frames.append(df.assign(series=name))
        fig.add_scatter(x=df["started"], y=df["value"], mode="lines+markers", name=name, line_color=theme.series(i),
                        hovertemplate="%{y:.2f} ms<extra>" + name + "</extra>")
    if frames:
        theme.style(fig, y_title=t("lat.median_rtt"), height=260)
        fig.update_yaxes(rangemode="tozero")
        ui.chart(fig, pd.concat(frames)[["run_id", "started", "label", "series", "value", "status"]], key="lat_hist")
    else:
        st.caption(t("ui.no_history"))
