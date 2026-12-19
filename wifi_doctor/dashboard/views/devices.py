from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...i18n import t
from .. import data, theme, ui

STATUS_FILTER = {"all": None, "online": data.ONLINE, "arp_only": data.ARP_ONLY}


def disconnect_help(gateway: str | None) -> str:
    """Manual instructions only: WiFi Doctor never logs in to the router or blocks devices."""
    page = f"`http://{gateway}`" if gateway else t("dev.router_address")
    return t("dev.disconnect_help", page=page)


def _kind_chart(df: pd.DataFrame) -> None:
    counts = df.assign(k=df["kind"].map(lambda k: t(f"dev.kind.{k}"))).groupby("k").size().sort_values()
    fig = go.Figure(go.Bar(x=counts.values, y=counts.index, orientation="h", marker_color=theme.series(0),
                           marker_line_width=0, text=counts.values, textposition="outside",
                           hovertemplate="%{y}: %{x}<extra></extra>"))
    theme.style(fig, x_title=t("unit.devices"), height=max(190, 48 * len(counts) + 70), legend=False)
    fig.update_xaxes(dtick=1, range=[0, int(counts.max()) + 0.9])
    ui.chart(fig, counts.rename(t("unit.devices")).reset_index(), key="dev_kinds")


def _presence_chart(df: pd.DataFrame) -> None:
    """Heat strip: one row per device, one column per recent discovery run."""
    if df.empty or not any(len(r) for r in df["recent"]):
        st.caption(t("dev.no_presence"))
        return
    width = max(len(r) for r in df["recent"])
    z = [[None] * (width - len(r)) + list(r) for r in df["recent"]]
    labels = [f"{n} ({ip})" for n, ip in zip(df["name"], df["ip"])]
    x = [f"−{width - 1 - i}" if i < width - 1 else t("dev.latest") for i in range(width)]
    tk = theme.tokens()
    fig = go.Figure(go.Heatmap(
        z=z, y=labels, x=x, zmin=0, zmax=1, showscale=False, xgap=3, ygap=3,
        colorscale=[[0, tk["surface2"]], [1, theme.status_color("good")]],
        customdata=[[("" if v is None else t("dev.seen") if v else t("dev.not_seen")) for v in row] for row in z],
        hovertemplate="%{y}<br>%{x}: %{customdata}<extra></extra>"))
    theme.style(fig, x_title=t("dev.presence_axis"), height=max(190, 34 * len(labels) + 80), legend=False)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(showgrid=False)
    fig.update_layout(margin=dict(b=40))
    ui.chart(fig, None, key="dev_presence")
    st.caption(t("dev.presence_caption"))


def _manage(df: pd.DataFrame, gateway: str | None) -> None:
    st.subheader(t("dev.manage"))
    st.caption(t("dev.manage_caption"))
    options = df["device_id"].tolist()
    labels = {r["device_id"]: f"{r['name']} · {r['ip']} · {t('dev.status.' + r['status'])}" for _, r in df.iterrows()}
    did = st.selectbox(t("dev.device"), options, format_func=lambda i: labels[i], key="dev_manage")
    row = df[df["device_id"] == did].iloc[0]
    rename, forget, disconnect = st.tabs([t("dev.tab.rename"), t("dev.tab.forget"), t("dev.tab.disconnect")])
    with rename:
        with st.form("dev_rename"):
            nick = st.text_input(t("dev.nickname"), value=row["nickname"], max_chars=40,
                                 placeholder=t("dev.nickname_ph"), help=t("dev.nickname_help"))
            if st.form_submit_button(t("dev.save_nickname"), type="primary"):
                data.set_nickname(did, nick)
                st.toast(t("dev.nick_saved") if nick.strip() else t("dev.nick_removed"), icon="✅")
                st.rerun()
    with forget:
        st.markdown(t("dev.forget_text", name=row["name"], runs=row["runs_seen"]))
        sure = st.checkbox(t("dev.forget_sure"), key=f"dev_sure_{did}")
        if st.button(t("dev.forget_button"), disabled=not sure, icon=":material/delete:", key="dev_forget"):
            n = data.forget_device(did)
            st.toast(t("dev.forgotten", n=n), icon="🗑️")
            st.rerun()
    with disconnect:
        st.markdown(disconnect_help(gateway))


def render() -> None:
    ui.header(t("page.devices"), t("dev.subtitle"))
    st.caption(t("dev.method"))
    run = ui.run_picker("devices", key="dev_run")
    if run is None:
        ui.empty_state(t("page.devices"))
        return
    ui.run_meta(run)
    mod = run.module("devices")
    df = data.devices_table(run)
    if df.empty:
        ui.unavailable(mod.get("module_status") or mod.get("devices_total"), t("page.devices"))
        return

    c = st.columns(4)
    ui.kpi(c[0], t("m.devices.devices_total"), mod.get("devices_total"), help=t("help.devices"),
           previous=data.previous_value(run, "devices", "devices_total"), trend=data.trend("devices", "devices_total"))
    ui.kpi(c[1], t("m.devices.devices_icmp"), mod.get("devices_icmp"), help=t("help.devices_icmp"))
    ui.kpi(c[2], t("m.devices.devices_silent_to_ping"), mod.get("devices_silent_to_ping"), help=t("help.devices_arp"))
    ui.kpi(c[3], t("m.devices.devices_randomized_mac"), mod.get("devices_randomized_mac"),
           help=t("help.devices_private"))

    st.subheader(t("dev.in_run"))
    f1, f2 = st.columns([2, 3], vertical_alignment="bottom")
    status = f1.segmented_control(t("col.status"), list(STATUS_FILTER), default="all", key="dev_status",
                                  format_func=lambda k: t(f"dev.filter.{k}")) or "all"
    q = f2.text_input(t("dev.search"), placeholder=t("dev.search_ph"), key="dev_q")
    view = df if STATUS_FILTER[status] is None else df[df["status"] == STATUS_FILTER[status]]
    if q.strip():
        needle = q.strip().lower()
        view = view[view["name"].str.lower().str.contains(needle, regex=False)
                    | view["ip"].str.contains(needle, regex=False)]
    shown = view.drop(columns=["device_id", "nickname"]).assign(
        status=view["status"].map(lambda s: t(f"dev.status.{s}")), kind=view["kind"].map(lambda k: t(f"dev.kind.{k}")))
    if ui.is_rtl():
        ui.table(shown.drop(columns=["recent"]).rename(columns={k: t(f"dev.col.{k}") for k in shown.columns}))
    else:
        ui.table(shown, column_config={
            "name": st.column_config.TextColumn(t("dev.col.name"), width="medium", help=t("dev.col.name_help")),
            "ip": st.column_config.TextColumn(t("dev.col.ip")),
            "status": st.column_config.TextColumn(t("dev.col.status"), help=t("dev.col.status_help")),
            "kind": st.column_config.TextColumn(t("dev.col.kind"), width="medium", help=t("dev.col.kind_help")),
            "presence_pct": st.column_config.ProgressColumn(t("dev.col.presence_pct"), format="%.0f%%", min_value=0,
                                                            max_value=100, help=t("dev.col.presence_help")),
            "recent": st.column_config.BarChartColumn(t("dev.col.recent"), y_min=0, y_max=1,
                                                      help=t("dev.col.recent_help")),
            "first_seen": st.column_config.DatetimeColumn(t("dev.col.first_seen"), format="YYYY-MM-DD HH:mm"),
            "last_seen": st.column_config.DatetimeColumn(t("dev.col.last_seen"), format="YYYY-MM-DD HH:mm"),
            "runs_seen": st.column_config.NumberColumn(t("dev.col.runs_seen"), format="%d"),
            "anon_id": st.column_config.TextColumn(t("dev.col.anon_id"), help=t("dev.col.anon_help")),
        })
    st.caption(t("dev.shown", n=len(view), total=len(df)))

    left, right = st.columns([2, 3])
    with left:
        st.subheader(t("dev.types"))
        _kind_chart(df)
    with right:
        st.subheader(t("dev.presence"))
        _presence_chart(df)

    _manage(df, run.context.gateway)

    st.subheader(t("dev.services"))
    types = mod.facts.get("bonjour_types", [])
    if types:
        st.markdown(" ".join(f"`{x}`" for x in types))
        st.caption(t("dev.services_caption"))
    else:
        st.caption(t("dev.no_services"))

    st.subheader(t("dev.count_history"))
    h = data.history_df("devices", "devices_total", "")
    if not h.empty:
        fig = go.Figure(go.Scatter(x=h["started"], y=h["value"], mode="lines+markers", line_color=theme.series(0),
                                   hovertemplate="%{y:.0f}<extra></extra>"))
        theme.style(fig, y_title=t("unit.devices"), height=240, legend=False)
        fig.update_yaxes(rangemode="tozero", dtick=1)
        ui.chart(fig, h[["run_id", "started", "label", "value"]], key="dev_hist")
