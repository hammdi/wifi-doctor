from __future__ import annotations

from dataclasses import replace

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...analysis import overall_health, ranked_bottlenecks
from ...analysis.recommendations import solutions
from ...core.config import QUICK
from ...core.models import Severity
from ...core.runner import Runner
from ...diagnostics.context import discover_context
from ...diagnostics.gateway import GatewayDiagnostic
from ...diagnostics.latency import LatencyDiagnostic
from ...explain import phy_vs_internet
from ...i18n import t
from ...optimization.compare import SYSTEM_DNS
from ...reporting.analytics import area_name
from .. import data, theme, ui

HEALTH_BOX = {"good": (st.success, "✅"), "good_unconfirmed": (st.success, "✅"), "fair": (st.warning, "⚠️"),
              "poor": (st.error, "⛔"), "unknown": (st.info, "ℹ️")}
LIVE_PROFILE = replace(QUICK, ping_count=10, gateway_ping_count=10, internet_targets=("1.1.1.1",))
AREA_KIND = {"ok": "good", "watch": "info", "problem": "warning"}


def _live_check() -> None:
    """Short ICMP check using the existing gateway/latency modules. Not stored."""
    ctx = discover_context(Runner())
    gw = GatewayDiagnostic().run(ctx, Runner(), LIVE_PROFILE)
    lat = LatencyDiagnostic().run(ctx, Runner(), LIVE_PROFILE)
    st.session_state["live"] = {"gw": gw, "lat": lat, "at": gw.finished_at}


def _live_section() -> None:
    st.subheader(t("ov.live"))
    st.caption(t("ov.live_caption"))
    auto = st.toggle(t("ov.live_auto"), key="live_auto", help=t("ov.live_auto_help"))

    def body() -> None:
        c1, c2 = st.columns([1, 4])
        if c1.button(t("ov.live_now"), key="live_now") or (auto and "live_ran_auto" in st.session_state):
            with st.spinner(t("ov.live_spinner")):
                _live_check()
        st.session_state["live_ran_auto"] = True
        live = st.session_state.get("live")
        if not live:
            c2.caption(t("ov.live_none"))
            return
        cols = st.columns(4)
        ui.kpi(cols[0], t("ov.live_gw_rtt"), live["gw"].get("rtt_median_ms", "gateway"))
        ui.kpi(cols[1], t("ov.live_gw_loss"), live["gw"].get("loss_pct", "gateway"))
        ui.kpi(cols[2], t("ov.live_inet_rtt"), live["lat"].get("rtt_median_ms", "1.1.1.1"))
        ui.kpi(cols[3], t("ov.live_inet_loss"), live["lat"].get("loss_pct", "1.1.1.1"))
        c2.caption(t("ov.live_last", time=f"{live['at'].astimezone():%H:%M:%S}"))

    st.fragment(body, run_every=30 if auto else None)()


TREND_METRICS = {
    "dl": [("speed", "download_mbps", "", "km.dl_apple"), ("speed", "cf_single_stream_mbps", "", "km.dl_cf")],
    "ul": [("speed", "upload_mbps", "", "km.ul_apple")],
    "lat": [("gateway", "rtt_median_ms", "gateway", "km.rtt_gw"), ("latency", "rtt_median_ms", "1.1.1.1", "km.rtt_inet")],
    "dns": [("dns", "dns_uncached_median_ms", SYSTEM_DNS, "km.dns_sys_u"),
            ("dns", "dns_cached_median_ms", SYSTEM_DNS, "km.dns_sys_c")],
    "sig": [("wifi", "rssi_dbm", "", "km.rssi")],
}
RANGES = {"7d": 7, "30d": 30, "1y": 365, "all": None}


def _kpi(col, label: str, run, module: str, metric: str, target: str = "", better: str = "", **kw) -> None:
    ui.kpi(col, label, data.get(run, module, metric, target or None), previous=data.previous_value(run, module, metric,
                                                                                                   target),
           better=better, trend=data.trend(module, metric, target), **kw)


def _health_donut(run) -> None:
    areas = _areas(run)
    counts = {k: sum(1 for v in areas.values() if v == k) for k in ("ok", "watch", "problem")}
    keys = [k for k in counts if counts[k]]
    tk = theme.tokens()
    fig = go.Figure(go.Pie(labels=[t(f"area_state.{k}") for k in keys], values=[counts[k] for k in keys], hole=0.72,
                           sort=False, direction="clockwise", textinfo="none",
                           marker=dict(colors=[theme.status_color(AREA_KIND[k]) for k in keys],
                                       line=dict(color=tk["surface"], width=3)),
                           hovertemplate="%{label}: %{value}<extra></extra>"))
    fig.add_annotation(text=f"<b>{counts['ok']}/{len(areas)}</b>", showarrow=False, y=0.56,
                       font=dict(size=30, color=tk["text"]))
    fig.add_annotation(text=t("ov.areas_ok"), showarrow=False, y=0.4, font=dict(size=12, color=tk["muted"]))
    theme.style(fig, height=260, legend=True)
    fig.update_layout(legend=dict(orientation="h", y=-0.05, x=0.5, xanchor="center", yanchor="top"),
                      margin=dict(l=8, r=8, t=8, b=8))
    rows = pd.DataFrame([{t("col.area"): area_name(k), t("col.status"): t(f"area_state.{v}")} for k, v in areas.items()])
    ui.chart(fig, rows, key="ov_donut")


def _trend_chart() -> None:
    which = st.segmented_control(t("ov.trend_metric"), list(TREND_METRICS), default="dl", key="ov_trend_metric",
                                 format_func=lambda k: t(f"ov.trend.{k}"), label_visibility="collapsed") or "dl"
    rng = st.segmented_control(t("ov.trend_range"), list(RANGES), default="all", key="ov_trend_range",
                               format_func=lambda k: t(f"ov.range.{k}"), label_visibility="collapsed") or "all"
    frames = []
    fig = go.Figure()
    for i, (module, metric, target, key) in enumerate(TREND_METRICS[which]):
        name = t(key)
        df = data.history_df(module, metric, target)
        df = df[(df["status"] != "unavailable") & df["value"].notna()]
        if RANGES[rng] and not df.empty:
            cutoff = pd.Timestamp.now(tz=df["started"].iloc[0].tzinfo) - pd.Timedelta(days=RANGES[rng])
            df = df[df["started"] >= cutoff]
        if df.empty:
            continue
        unit = df["unit"].iloc[0]
        fig.add_scatter(x=df["started"], y=df["value"], mode="lines+markers", name=name, line_color=theme.series(i),
                        fill="tozeroy" if i == 0 and len(TREND_METRICS[which]) == 1 else None,
                        customdata=df[["run_id", "label"]],
                        hovertemplate="%{y:.3g} " + unit + "<br>#%{customdata[0]} · %{customdata[1]}<extra>"
                                      + name + "</extra>")
        frames.append(df.assign(series=name))
    if not frames:
        st.caption(t("ov.trend_empty"))
        return
    unit = frames[0]["unit"].iloc[0]
    theme.style(fig, y_title=unit, height=260, legend=len(frames) > 1)
    if which != "sig":
        fig.update_yaxes(rangemode="tozero")
    ui.chart(fig, pd.concat(frames)[["run_id", "started", "label", "series", "value", "unit", "status"]],
             key="ov_trend")


def _plain_words(run) -> None:
    """Four sentences a non-specialist needs, built from the explanations."""
    dl = data.get(run, "speed", "download_mbps")
    dlv = dl.numeric if dl is not None and dl.available else None
    items = [("download", dl), ("phy", data.get(run, "wifi", "tx_rate_mbps")),
             ("rtt_inet", data.get(run, "latency", "rtt_median_ms", "1.1.1.1")), ("dns_uncached", _system_dns(run))]
    lines = []
    for topic, m in items:
        e = ui.explanation_for(topic, m, context={"download": dlv})
        if e.status != "unavailable":
            lines.append(f"- **{e.title} — {e.value_text}** · {e.rating_label}: {e.meaning}")
    if lines:
        with st.container(border=True):
            st.markdown(f"**{t('ov.plain')}**")
            st.markdown("\n".join(lines))
            phy = data.get(run, "wifi", "tx_rate_mbps")
            st.caption(phy_vs_internet(phy.numeric if phy is not None and phy.available else None, dlv))


def render() -> None:
    ui.header(t("page.overview"), t("ov.subtitle"))
    run = data.latest_run()
    if run is None:
        ui.empty_state(t("page.overview"))
        return
    health = overall_health(run)
    box, icon = HEALTH_BOX[health.level]
    box(f"**{t('ov.health', health=health.text('title'))}** — {health.text('text')}", icon=icon)
    ui.run_meta(run)
    _plain_words(run)

    dlm = data.get(run, "speed", "download_mbps")
    ctx = {"download": dlm.numeric if dlm is not None and dlm.available else None}
    c = st.columns(4)
    _kpi(c[0], t("km.dl_apple"), run, "speed", "download_mbps", better="higher", topic="download")
    _kpi(c[1], t("km.ul_apple"), run, "speed", "upload_mbps", better="higher", topic="upload")
    _kpi(c[2], t("km.rtt_inet"), run, "latency", "rtt_median_ms", "1.1.1.1", better="lower", topic="rtt_inet")
    _kpi(c[3], t("km.rssi"), run, "wifi", "rssi_dbm", better="higher", topic="rssi")

    left, right = st.columns([2, 3])
    with left:
        st.subheader(t("ov.by_area"))
        _health_donut(run)
    with right:
        st.subheader(t("ov.trend"))
        _trend_chart()

    st.subheader(t("ov.more"))
    c = st.columns(4)
    _kpi(c[0], t("km.dl_cf"), run, "speed", "cf_single_stream_mbps", topic="short_transfer", context=ctx)
    _kpi(c[1], t("km.jit_inet"), run, "latency", "jitter_ms", "1.1.1.1", better="lower", topic="jitter")
    _kpi(c[2], t("km.loss_inet"), run, "latency", "loss_pct", "1.1.1.1", better="lower", topic="loss")
    _kpi(c[3], t("km.rtt_gw"), run, "gateway", "rtt_median_ms", "gateway", better="lower", topic="rtt_gw")
    c = st.columns(4)
    ui.kpi(c[0], t("km.dns_sys_u"), _system_dns(run), topic="dns_uncached",
           previous=data.previous_value(run, "dns", "dns_uncached_median_ms", SYSTEM_DNS), better="lower",
           trend=data.trend("dns", "dns_uncached_median_ms", SYSTEM_DNS))
    _kpi(c[1], t("km.snr"), run, "wifi", "snr_db", better="higher", topic="snr")
    _kpi(c[2], t("km.phy"), run, "wifi", "tx_rate_mbps", better="higher", topic="phy", context=ctx)
    ch, band, width = (data.get(run, "wifi", m) for m in ("channel", "band", "channel_width_mhz"))
    override = (f"{band.value} GHz · {int(ch.numeric)}"
                if ch and band and width and ch.available and band.available and width.available else None)
    ui.kpi(c[3], t("ov.band_channel"), ch, value_override=override,
           help=t("ov.band_channel_help", width=int(width.numeric) if width and width.available else "—"))
    ui.provenance_legend()

    st.subheader(t("ov.solutions"))
    sols = solutions(run.issues)
    if not sols:
        st.success(t("ov.no_solution"), icon="✅")
    else:
        st.caption(t("ov.solutions_caption"))
        cols = st.columns(2)
        for n, sol in enumerate(sols[:6]):
            with cols[n % 2]:
                ui.solution_card(sol)

    st.subheader(t("ov.findings"))
    ranked = ranked_bottlenecks(run.issues)
    if not ranked:
        st.success(t("ov.no_bottleneck"), icon="✅")
    for issue in ranked[:5]:
        ui.issue_card(issue)
    info = [i for i in run.issues if i.severity == Severity.INFO and i not in ranked]
    if info:
        with st.expander(t("ov.other_obs", n=len(info))):
            for i in info:
                ui.issue_card(i)

    _live_section()


def _system_dns(run):
    dns = run.context.dns_servers[0] if run.context.dns_servers else None
    return data.get(run, "dns", "dns_uncached_median_ms", dns) if dns else None


def _areas(run) -> dict[str, str]:
    from ...reporting.analytics import _areas as areas
    return areas(run)
