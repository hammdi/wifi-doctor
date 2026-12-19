"""Learn: plain-language explanations of every important metric (14 questions each, with the
user's own values), the key distinctions, the glossary and the indicative thresholds."""

from __future__ import annotations

from dataclasses import fields

import pandas as pd
import streamlit as st

from ...analysis.thresholds import Thresholds, load_thresholds, overrides_path
from ...explain import TOPICS, glossary, phy_vs_internet
from ...i18n import t
from ...reporting.analytics import KEY_BY_NAME, _measure
from .. import data, ui


def render() -> None:
    ui.header(t("page.learn"), t("learn.subtitle"))
    run = data.latest_run()
    tabs = st.tabs([t("learn.tab.metrics"), t("learn.tab.distinctions"), t("learn.tab.glossary"),
                    t("learn.tab.thresholds")])
    with tabs[0]:
        topic = st.selectbox(t("learn.pick"), list(TOPICS), format_func=lambda k: t(f"ex.{k}.title"), key="learn_topic")
        m = _measure(run, KEY_BY_NAME[TOPICS[topic].metric_key]) if run is not None else None
        dl = data.get(run, "speed", "download_mbps") if run is not None else None
        e = ui.explanation_for(topic, m, context={"download": dl.numeric if dl is not None and dl.available else None})
        ui.explain_body(e, full=st.toggle(t("learn.full"), value=True, key="learn_full"))
    with tabs[1]:
        phy = data.get(run, "wifi", "tx_rate_mbps") if run is not None else None
        dl = data.get(run, "speed", "download_mbps") if run is not None else None
        st.markdown(f"#### {t('ex.phy_vs_internet.title')}")
        st.markdown(phy_vs_internet(phy.numeric if phy is not None and phy.available else None,
                                    dl.numeric if dl is not None and dl.available else None))
        for key in ("link_vs_internet", "four_measures", "sustained_vs_short", "icmp_vs_app", "facts_vs_hypotheses"):
            st.markdown(f"#### {t(f'learn.{key}.title')}")
            st.markdown(t(f"learn.{key}.text"))
    with tabs[2]:
        q = st.text_input(t("learn.search"), key="learn_q")
        rows = [(term, d) for _, term, d in glossary() if not q or q.lower() in (term + d).lower()]
        for term, d in rows:
            st.markdown(f"**{term}** — {d}")
        if not rows:
            st.caption(t("learn.no_match"))
    with tabs[3]:
        st.markdown(t("learn.thresholds_intro", path=str(overrides_path())))
        cur, default = load_thresholds(), Thresholds()
        rows = [{t("learn.col.name"): f.name, t("learn.col.value"): getattr(cur, f.name),
                 t("learn.col.default"): getattr(default, f.name),
                 t("learn.col.overridden"): t("word.yes") if getattr(cur, f.name) != getattr(default, f.name)
                 else ""} for f in fields(Thresholds)]
        ui.table(pd.DataFrame(rows))
