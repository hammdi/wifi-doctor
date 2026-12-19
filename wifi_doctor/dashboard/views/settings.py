"""Settings: language, theme, explanation level and the user-provided network facts.

User-provided facts (subscribed plan, router model and where it comes from, connection type)
are labelled "user-provided" everywhere and never presented as measurements. No password or
credential field exists."""

from __future__ import annotations

import streamlit as st

from ...core.prefs import load_prefs, save_prefs
from ...i18n import LANGS, NAMES, t
from .. import ui

CONNECTION_TYPES = ["", "fibre", "dsl", "cable", "mobile", "satellite", "other"]


def render() -> None:
    ui.header(t("page.settings"), t("set.subtitle"))
    p = load_prefs()
    st.subheader(t("set.display"))
    c1, c2 = st.columns(2)
    level = c1.radio(t("set.level"), ["beginner", "technical"], index=["beginner", "technical"].index(p.detail_level),
                     format_func=lambda k: t(f"set.level.{k}"), horizontal=True, help=t("set.level_help"))
    if level != p.detail_level:
        save_prefs(detail_level=level)
    c2.caption(t("set.lang_theme_hint"))

    st.subheader(t("set.facts"))
    st.markdown(t("set.facts_intro"))
    with st.form("set_facts"):
        c1, c2 = st.columns(2)
        down = c1.number_input(t("set.plan_down"), min_value=0.0, max_value=100_000.0, value=p.plan_down_mbps,
                               step=10.0, placeholder=t("word.unknown"))
        up = c2.number_input(t("set.plan_up"), min_value=0.0, max_value=100_000.0, value=p.plan_up_mbps, step=5.0,
                             placeholder=t("word.unknown"))
        router = c1.text_input(t("set.router"), value=p.router_model, max_chars=80, placeholder="Huawei …")
        source = c2.text_input(t("set.router_source"), value=p.router_model_source, max_chars=200,
                               help=t("set.router_source_help"))
        conn = c1.selectbox(t("set.connection"), CONNECTION_TYPES,
                            index=CONNECTION_TYPES.index(p.connection_type) if p.connection_type in CONNECTION_TYPES
                            else 0, format_func=lambda k: t(f"conn.{k or 'none'}"))
        if st.form_submit_button(t("common.save"), type="primary"):
            save_prefs(router_model=router.strip(), router_model_source=source.strip(), connection_type=conn,
                       plan_down_mbps=down or None, plan_up_mbps=up or None)
            st.toast(t("set.saved"), icon="✅")
    st.caption(t("set.never_password"))
    st.caption(" · ".join(f"{NAMES[k]}" for k in LANGS))
