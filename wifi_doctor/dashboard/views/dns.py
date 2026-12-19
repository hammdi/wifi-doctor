from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...i18n import t
from .. import data, theme, ui

CLASSES = ("cached", "uncached", "first")


def render() -> None:
    ui.header(t("page.dns"), t("dns.subtitle"))
    run = ui.run_picker("dns", key="dns_run")
    if run is None:
        ui.empty_state(t("page.dns"))
        return
    ui.run_meta(run)
    mod = run.module("dns")
    system = mod.facts.get("system_resolvers", [])
    resolvers = mod.facts.get("resolvers", [])
    if not resolvers:
        ui.unavailable(mod.get("dns_cached_median_ms"), t("page.dns"))
        return
    sys_dns = system[0] if system else None
    c = st.columns(2)
    ui.kpi(c[0], t("km.dns_sys_u"), mod.get("dns_uncached_median_ms", sys_dns) if sys_dns else None,
           topic="dns_uncached")
    ui.kpi(c[1], t("km.dns_sys_c"), mod.get("dns_cached_median_ms", sys_dns) if sys_dns else None, topic="dns_cached")

    def name(r: str) -> str:
        return f"{r} ({t('word.system')})" if r in system else r

    rows = []
    for r in resolvers:
        row = {t("col.resolver"): name(r)}
        for cls in CLASSES:
            med, p90 = mod.get(f"dns_{cls}_median_ms", r), mod.get(f"dns_{cls}_p90_ms", r)
            row[t(f"dns.col.{cls}_median")] = med.numeric if med is not None and med.available else None
            row[t(f"dns.col.{cls}_p90")] = p90.numeric if p90 is not None and p90.available else None
        fail = mod.get("dns_failure_pct", r)
        row[t("dns.col.failures")] = fail.numeric if fail else None
        row[t("dns.col.queries")] = fail.n if fail else None
        rows.append(row)
    df = pd.DataFrame(rows)

    fig = go.Figure()
    for i, cls in enumerate(CLASSES):
        label = t(f"dns.class.{cls}")
        fig.add_bar(x=df[t("col.resolver")], y=df[t(f"dns.col.{cls}_median")], name=label, marker_color=theme.series(i),
                    customdata=df[t(f"dns.col.{cls}_p90")],
                    hovertemplate="%{x}<br>%{y:.1f} ms · p90 %{customdata:.1f} ms<extra>" + label + "</extra>")
    theme.style(fig, y_title=t("dns.axis"), height=320)
    fig.update_layout(barmode="group")
    st.subheader(t("dns.by_resolver"))
    ui.chart(fig, df, key="dns_bars")
    st.caption(t("dns.caption"))

    found = ui.issues_for(run, ("dns.",))
    st.subheader(t("ui.findings"))
    if found:
        for n, i in enumerate(found):
            ui.issue_card(i, expanded=n == 0)
    else:
        st.success(t("dns.no_problem"), icon="✅")
    st.info(t("dns.never_changes"), icon="🛡️")

    st.subheader(t("dns.history"))
    h = data.history_df("dns", "dns_uncached_median_ms", "*")
    if h.empty:
        st.caption(t("ui.no_history"))
        return
    fig = go.Figure()
    for i, (target, g) in enumerate(h.groupby("target", sort=False)):
        fig.add_scatter(x=g["started"], y=g["value"], mode="lines+markers", name=name(target),
                        line_color=theme.series(i % 4), hovertemplate="%{y:.1f} ms<extra>" + name(target) + "</extra>")
    theme.style(fig, y_title=t("dns.axis"), height=280)
    fig.update_yaxes(rangemode="tozero")
    ui.chart(fig, h[["run_id", "started", "label", "target", "value", "status"]], key="dns_hist")
