"""WiFi Doctor Assistant page: questions answered from stored measurements, deterministic by
default, optionally rephrased by a local Ollama model. No command is ever executed."""

from __future__ import annotations

import streamlit as st

from ...assistant import ask, build_facts, ollama
from ...core.prefs import load_prefs, save_prefs
from ...i18n import get_lang, t
from ...reporting.analytics import NoData, ReportSpec, build_report_data
from .. import data, ui

HISTORY_KEY = "assistant_history"


@st.cache_data(ttl=30, show_spinner=False)
def _status() -> ollama.Status:
    return ollama.status()


def _sheet(run_ids: list[int], lang: str):
    from datetime import datetime, timezone
    with data.open_db() as db:
        d = build_report_data(db, ReportSpec(run_ids=run_ids, lang=lang), generated_at=datetime.now(timezone.utc),
                              prefs=load_prefs())
    return build_facts(d)


def _config() -> tuple[str, str]:
    prefs = load_prefs()
    stt = _status()
    with st.expander(t("asp.config"), expanded=False):
        c = st.columns(3)
        c[0].metric(t("asp.installed"), t("word.yes") if stt.installed else t("word.no"), border=True)
        c[1].metric(t("asp.running"), t("word.yes") if stt.running else t("word.no"), border=True)
        c[2].metric(t("asp.models"), len(stt.models), border=True)
        st.caption(t("asp.url", url=stt.url))
        backend = st.radio(t("asp.backend"), ["auto", "deterministic", "ollama"], horizontal=True,
                           index=["auto", "deterministic", "ollama"].index(prefs.assistant_backend),
                           format_func=lambda k: t(f"asp.backend.{k}"), key="asp_backend")
        model = prefs.ollama_model
        if stt.models:
            default = ollama.pick_model(stt.models, prefs.ollama_model) or stt.models[0]
            model = st.selectbox(t("asp.model"), stt.models, index=stt.models.index(default), key="asp_model",
                                 help=t("asp.model_help"))
        else:
            st.info(t("asp.no_models"), icon="ℹ️")
        if backend != prefs.assistant_backend or (model and model != prefs.ollama_model):
            save_prefs(assistant_backend=backend, ollama_model=model or "")
        if st.button(t("asp.recheck"), icon=":material/refresh:"):
            _status.clear()
            st.rerun()
        st.caption(t("asp.privacy"))
    active = ollama.pick_model(stt.models, model) if stt.available and backend != "deterministic" else None
    return backend, active or ""


def render() -> None:
    ui.header(t("page.assistant"), t("asp.subtitle"))
    runs = data.all_runs()
    if not runs:
        ui.empty_state(t("page.assistant"))
        return
    backend, model = _config()
    mode = t("asp.mode_llm", model=model) if model else t("asp.mode_det")
    st.caption(t("asp.active", mode=mode))

    scope = st.radio(t("asp.scope"), ["all", "latest"], horizontal=True, key="asp_scope",
                     format_func=lambda k: t(f"asp.scope.{k}"))
    ids = [r.run_id for r in runs] if scope == "all" else [runs[-1].run_id]
    try:
        sheet = _sheet(ids, get_lang())
    except NoData:
        ui.empty_state(t("page.assistant"))
        return

    st.markdown(f"**{t('asp.examples')}**")
    cols = st.columns(2)
    picked = None
    for i in range(1, 11):
        if cols[(i - 1) % 2].button(t(f"as.example.{i}"), key=f"asp_ex_{i}", width="stretch"):
            picked = t(f"as.example.{i}")

    history = st.session_state.setdefault(HISTORY_KEY, [])
    for h in history:
        with st.chat_message(h["role"]):
            st.markdown(h["content"])
            if h.get("note"):
                st.caption(h["note"])
    question = st.chat_input(t("asp.placeholder")) or picked
    if question:
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            with st.spinner(t("asp.thinking")):
                ans = ask(question, sheet, backend=backend, model=model,
                          history=[{"role": h["role"], "content": h["content"]} for h in history])
            body = ans.markdown(get_lang())
            st.markdown(body)
            note = t("asp.source_det") if ans.backend == "deterministic" else t("asp.source_llm", model=ans.backend[7:])
            if ans.backend != "deterministic":
                note += " " + t("asp.disclaimer")
            if ans.warning:
                st.warning(ans.warning, icon="⚠️")
            st.caption(note)
            cited = [f for f in sheet.facts if f.id in ans.cited]
            if cited:
                with st.expander(t("asp.facts_used", n=len(cited))):
                    for f in cited:
                        st.markdown(f"- `{f.id}` {f.label}: **{f.value}** · {f.evidence}"
                                    + (f" — {f.detail}" if f.detail else ""))
        history += [{"role": "user", "content": question}, {"role": "assistant", "content": body, "note": note}]
    if history and st.button(t("asp.clear"), icon=":material/delete_sweep:"):
        st.session_state[HISTORY_KEY] = []
        st.rerun()
    with st.expander(t("asp.all_facts", n=len(sheet.facts))):
        st.code(sheet.text(), language="text")
