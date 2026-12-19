from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...core.prefs import load_prefs
from ...i18n import t
from .. import data, theme, ui


def _history_chart(metrics: list[tuple[str, str]], key: str, y_title: str, plan: float | None = None) -> None:
    fig, frames = go.Figure(), []
    for i, (metric, name_key) in enumerate(metrics):
        name = t(name_key)
        df = data.history_df("speed", metric, "")
        df = df[df["value"].notna()]
        if df.empty:
            continue
        frames.append(df.assign(series=name))
        fig.add_scatter(x=df["started"], y=df["value"], mode="lines+markers", name=name, line_color=theme.series(i),
                        customdata=df[["run_id", "label"]],
                        hovertemplate="%{y:.1f}<br>#%{customdata[0]} · %{customdata[1]}<extra>" + name + "</extra>")
    if not frames:
        st.caption(t("ui.no_history"))
        return
    theme.style(fig, y_title=y_title, height=280)
    if plan:
        theme.reference_line(fig, plan, t("sp.plan_line", v=f"{plan:g}"))
    fig.update_yaxes(rangemode="tozero")
    ui.chart(fig, pd.concat(frames)[["run_id", "started", "label", "series", "value", "unit", "status"]], key=key)


def _conditions() -> pd.DataFrame:
    rows = []
    for rid in data.run_ids_with("speed")[:30]:
        run = data.load_run(rid)
        g = lambda *a: data.get(run, *a)  # noqa: E731

        def val(m):
            return m.numeric if m is not None and m.available else None

        sp = run.module("speed")
        rows.append({
            t("col.run"): rid, t("col.started"): run.started_at.astimezone(), t("col.label"): run.label,
            t("col.profile"): t(f"app.profile.{run.profile}") if run.profile in ("quick", "full") else run.profile, t("col.period"): t(f"tod.period.{_period(run)}"),
            t("col.rounds"): sp.facts.get("rounds"),
            t("sp.col.endpoint"): ", ".join(sp.facts.get("endpoints", [])),
            t("sp.col.base_rtt"): val(g("speed", "base_rtt_ms")),
            t("sp.col.inet_rtt"): val(g("latency", "rtt_median_ms", "1.1.1.1")),
            t("sp.col.rssi"): val(g("wifi", "rssi_dbm")), t("sp.col.phy"): val(g("wifi", "tx_rate_mbps")),
            t("sp.col.bg_rx"): val(g("interface", "idle_rx_kbps")),
            t("sp.col.bg_tx"): val(g("interface", "idle_tx_kbps")),
        })
    return pd.DataFrame(rows)


def _period(run) -> str:
    from ...analysis.timeofday import period_of
    return period_of(run.started_at)


def render() -> None:
    ui.header(t("page.speed"), t("sp.subtitle"))
    run = ui.run_picker("speed", key="speed_run")
    if run is None:
        ui.empty_state(t("page.speed"))
        return
    ui.run_meta(run)
    prefs = load_prefs()
    dl, cf, ul = (data.get(run, "speed", m) for m in ("download_mbps", "cf_single_stream_mbps", "upload_mbps"))
    ctx = {"download": dl.numeric if dl is not None and dl.available else None}

    st.subheader(t("sp.sustained_vs_short"))
    c = st.columns(4)
    ui.kpi(c[0], t("km.dl_apple"), dl, topic="download")
    ui.kpi(c[1], t("km.ul_apple"), ul, topic="upload")
    ui.kpi(c[2], t("km.dl_cf"), cf, topic="short_transfer", context=ctx)
    plan = prefs.plan_down_mbps
    if plan and dl is not None and dl.available:
        c[3].metric(t("sp.vs_plan"), f"{100 * dl.numeric / plan:.0f} %", border=True,
                    help=t("sp.vs_plan_help", plan=f"{plan:g}"))
        c[3].caption(f"{ui.prov('measured')} / {ui.prov('user-provided')}")
    else:
        c[3].metric(t("sp.vs_plan"), "—", border=True, help=t("sp.no_plan_help"))
        c[3].caption(t("sp.no_plan"))
    st.info(t("sp.m1_note"), icon="🔬")

    rounds = []
    for name_key, m in (("sp.series.sustained", dl), ("sp.series.short", cf)):
        if m is not None and m.samples:
            rounds += [{t("col.series"): t(name_key), t("col.round"): i + 1, "Mbps": v} for i, v in enumerate(m.samples)]
    if rounds:
        df = pd.DataFrame(rounds)
        fig = go.Figure()
        for i, (name, g) in enumerate(df.groupby(t("col.series"), sort=False)):
            fig.add_scatter(x=g[t("col.round")], y=g["Mbps"], mode="lines+markers", name=name,
                            line_color=theme.series(i), hovertemplate="%{x}: %{y:.1f} Mbps<extra>" + name + "</extra>")
        theme.style(fig, y_title="Mbps", x_title=t("col.round"), height=260)
        fig.update_xaxes(dtick=1)
        fig.update_yaxes(rangemode="tozero")
        ui.chart(fig, df, key="speed_rounds")
    elif cf is not None and not cf.available:
        ui.unavailable(cf, t("km.dl_cf"))

    st.subheader(t("sp.what_limits"))
    found = ui.issues_for(run, ("isp.", "wifi.link_limits_throughput", "measurement.throughput"))
    if found:
        for n, i in enumerate(found):
            ui.issue_card(i, expanded=n == 0)
    else:
        st.info(t("sp.no_limit"), icon="ℹ️")
    st.caption(t("sp.server_dependence"))

    st.subheader(t("sp.dl_history"))
    _history_chart([("download_mbps", "km.dl_apple"), ("cf_single_stream_mbps", "km.dl_cf")], "speed_hist_dl", "Mbps",
                   plan)
    st.subheader(t("sp.ul_history"))
    _history_chart([("upload_mbps", "km.ul_apple")], "speed_hist_ul", "Mbps", prefs.plan_up_mbps)
    st.caption(t("sp.upload_note"))

    st.subheader(t("sp.conditions"))
    ui.table(_conditions(), column_config={t("col.started"): st.column_config.DatetimeColumn(format="YYYY-MM-DD HH:mm")})
