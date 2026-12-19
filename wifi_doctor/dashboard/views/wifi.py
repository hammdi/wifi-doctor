from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...analysis.cca import MIN_CAPTURES
from ...analysis.thresholds import load_thresholds
from ...core.models import Measurement, RunResult, Status
from ...diagnostics.privileged import SRC
from ...i18n import t
from ...i18n.tech import reason_text
from ...reporting.analytics import CCA_REASONS
from ...reporting.fmt import num
from .. import actions, data, theme, ui


def _cli() -> str:
    """Absolute, quoted path: the command works from any folder the Terminal opens in."""
    return f'"{Path(sys.executable).with_name("wifi-doctor")}"'


def _import_feedback(rid: int, run: RunResult) -> None:
    mod = run.modules["wifi_privileged"]
    if rid < 0:
        st.error(t(f"wifi.err.{mod.facts.get('problem', 'no_section')}"))
        return
    cca = mod.get("cca_pct")
    if cca is not None and cca.available:
        st.success(t("wifi.priv_ok_cca", id=rid, cca=num(cca.numeric)))
    else:
        st.warning(t("wifi.priv_ok_no_cca", id=rid, reason=reason_text(cca.detail if cca is not None else None)))
    if mod.facts.get("recognised_by") == "fields":
        st.caption(t("wifi.priv_partial"))


def _privileged_section() -> None:
    st.subheader(t("wifi.priv_title"))
    st.markdown(t("wifi.priv_intro"))
    st.markdown(t("wifi.priv_step1"))
    st.code(f"sudo wdutil info | {_cli()} wdutil-import -", language="bash")
    st.markdown(t("wifi.priv_step2", need=MIN_CAPTURES))
    with st.expander(t("wifi.priv_what")):
        st.markdown(t("wifi.priv_explanation"))
    with st.expander(t("wifi.priv_paste")):
        st.markdown(t("wifi.priv_alt"))
        st.code("sudo wdutil info > ~/Desktop/wdutil.txt", language="bash")
        with st.form("wdutil_form", clear_on_submit=True):
            up = st.file_uploader(t("wifi.priv_upload"), type=["txt", "log"], key="wdutil_file")
            text = st.text_area(t("wifi.priv_area"), height=160, help=t("wifi.priv_area_help"))
            if st.form_submit_button(t("wifi.priv_import")):
                _import_feedback(*actions.import_wdutil_text(up.getvalue() if up is not None else text))
    imp = data.wdutil_latest()
    if imp is not None:
        st.markdown(t("wifi.priv_latest", id=imp.run_id, date=f"{imp.started_at.astimezone():%Y-%m-%d %H:%M}"))
        df = data.measurements_df(imp, "wifi_privileged")
        ui.table(pd.DataFrame({t("col.metric"): [t(f"m.wifi_privileged.{m}") for m in df["metric"]],
                               t("col.value"): df["value"].astype(str), t("col.unit"): [ui.unit_text(u) for u in df["unit"]],
                               t("col.status"): [ui.prov(s) for s in df["status"]]}))


def render() -> None:
    th = load_thresholds()
    ui.header(t("page.wifi"), t("wifi.subtitle"))
    run = ui.run_picker("wifi", key="wifi_run")
    if run is None:
        ui.empty_state(t("page.wifi"))
        _privileged_section()
        return
    ui.run_meta(run)
    mod = run.module("wifi")
    rssi = mod.get("rssi_dbm")
    if rssi is None or rssi.status == Status.UNAVAILABLE:
        reason = reason_text(rssi.detail if rssi else None)
        st.warning(t("wifi.unavailable", reason=reason), icon="⚠️")
        _privileged_section()
        return

    st.markdown(t("wifi.identity", ssid=ui.ssid_text(run.context.ssid), card=mod.facts.get("card_type") or "—",
                  phy=mod.facts.get("supported_phy") or "—"))
    dl = data.get(run, "speed", "download_mbps")
    ctx = {"download": dl.numeric if dl is not None and dl.available else None}
    c = st.columns(4)
    ui.kpi(c[0], t("km.rssi"), rssi, topic="rssi")
    ui.kpi(c[1], t("km.noise"), mod.get("noise_dbm"), help=t("help.noise"))
    ui.kpi(c[2], t("km.snr"), mod.get("snr_db"), topic="snr")
    ui.kpi(c[3], t("km.phy"), mod.get("tx_rate_mbps"), topic="phy", context=ctx)
    c = st.columns(4)
    band, ch, width = mod.get("band"), mod.get("channel"), mod.get("channel_width_mhz")
    ui.kpi(c[0], t("env.band"), band, value_override=f"{band.value} GHz" if band and band.available else None)
    ui.kpi(c[1], t("wifi.channel_width"), ch, help=t("gl.channel_width.def"),
           value_override=(f"{int(ch.numeric)} / {int(width.numeric)} MHz"
                           if ch and width and ch.available and width.available else None))
    ui.kpi(c[2], t("env.phy_mode"), mod.get("phy_mode"))
    ui.kpi(c[3], t("m.wifi.channel_changes"), mod.get("channel_changes"), help=t("help.channel_changes"))
    ui.provenance_legend()
    with st.container(border=True):
        from ...explain import phy_vs_internet
        st.markdown(f"**{t('ex.phy_vs_internet.title')}**")
        phy = mod.get("tx_rate_mbps")
        st.markdown(phy_vs_internet(phy.numeric if phy is not None and phy.available else None, ctx["download"]))

    st.subheader(t("wifi.signal_over_time"))
    if rssi.samples:
        fig = go.Figure()
        fig.add_scatter(x=list(range(1, len(rssi.samples) + 1)), y=rssi.samples, mode="lines+markers", name="RSSI",
                        line_color=theme.series(0), hovertemplate="%{x}: %{y} dBm<extra></extra>")
        for level, key in ((th.rssi_fair, "pdf.fig.ref_fair"), (th.rssi_weak, "pdf.fig.ref_weak")):
            theme.reference_line(fig, level, t(key, v=f"{level:.0f}"))
        theme.style(fig, y_title="dBm", x_title=t("wifi.snapshot_axis"), height=260, legend=False)
        fig.update_yaxes(range=[min(-90, min(rssi.samples) - 5), max(-30, max(rssi.samples) + 5)])
        ui.chart(fig, pd.DataFrame({t("col.sample"): range(1, len(rssi.samples) + 1), "dBm": rssi.samples}),
                 key="wifi_rssi")
    weak = ui.issues_for(run, ("wifi.weak_signal", "wifi.unstable_signal", "wifi.band_24"))
    if weak:
        for i in weak:
            ui.issue_card(i, expanded=True)
    elif rssi.numeric is not None and rssi.numeric > th.rssi_fair:
        st.success(t("wifi.signal_ok", v=f"{th.rssi_fair:.0f}"), icon="✅")

    st.subheader(t("wifi.congestion"))
    cca = data.cca()
    if cca.available:
        m = Measurement("cca_pct", cca.median, "%", Status.MEASURED, SRC, n=len(cca.points))
        ui.kpi(st.container(), t("km.cca"), m, topic="channel_util", provenance="imported")
        st.caption(t("wifi.cca_progress", n=len(cca.points), median=num(cca.median), lo=num(min(cca.values)),
                     hi=num(max(cca.values)), date=f"{cca.last_at.astimezone():%Y-%m-%d %H:%M}", need=MIN_CAPTURES))
    else:
        st.info(t("ui.unavailable_box", what=t("km.cca"), reason=reason_text(CCA_REASONS[cca.state])), icon="ℹ️")
    st.caption(t("wifi.cca_states"))
    st.caption(t("wifi.congestion_caption"))
    with st.expander(t("wifi.cached_scan")):
        st.warning(t("wifi.cached_warning"), icon="⚠️")
        blocks = mod.facts.get("blocks_5g_80") or {}
        if blocks:
            ui.table(pd.DataFrame([{t("wifi.col.block"): f"{int(b)}–{int(b) + 12}", t("wifi.col.networks"): v["networks"],
                                    t("wifi.col.dfs"): t("word.yes") if v["dfs"] else t("word.no")}
                                   for b, v in sorted(blocks.items(), key=lambda kv: int(kv[0]))]))
        occ = mod.facts.get("channels_24_occupancy") or {}
        if occ:
            ui.table(pd.DataFrame([{t("wifi.col.ch24"): int(c), t("wifi.col.overlap"): k}
                                   for c, k in sorted(occ.items(), key=lambda kv: int(kv[0]))]))
        est = [m for m in mod.measurements if m.status == Status.ESTIMATED]
        ui.table(pd.DataFrame([{t("col.metric"): t(f"m.wifi.{m.metric}"), t("col.value"): str(m.value),
                                t("col.status"): ui.prov("estimated")} for m in est]))
        for i in ui.issues_for(run, ("wifi.channel_overlap",)):
            ui.issue_card(i)
    unavailable = [m for m in mod.measurements if m.status == Status.UNAVAILABLE
                   and not (m.metric == "channel_utilisation_pct" and cca.available)]
    if unavailable:
        st.markdown(f"**{t('wifi.unavailable_title')}**")
        ui.table(pd.DataFrame([{t("col.metric"): t(f"m.wifi.{m.metric}"), t("col.why_unavailable"): reason_text(m.detail).replace("`", "")}
                               for m in unavailable]))

    _privileged_section()
