"""WiFi Doctor dashboard (Streamlit). Launch with: wifi-doctor dashboard

Read-only: the dashboard displays stored results and can start the same read-only
diagnostic engine as the CLI. It never changes router, macOS network, DNS, firewall
or Wi-Fi settings, and never runs privileged commands.

Language (French by default, English, Arabic with a right-to-left layout) and theme are
stored in data/preferences.json, so they survive page changes and restarts.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):  # executed by `streamlit run path/to/app.py`
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

from wifi_doctor import __version__
from wifi_doctor.core.config import db_path, setup_logging
from wifi_doctor.core.prefs import load_prefs, save_prefs
from wifi_doctor.diagnostics import MODULE_ORDER
from wifi_doctor.dashboard import actions, theme, ui
from wifi_doctor.dashboard.views import (assistant, devices, dns, experiments, history, latency, learn, optimization,
                                         overview, reports, settings, speed, wifi)
from wifi_doctor.i18n import LANGS, NAMES, set_lang, t

ASSETS = Path(__file__).resolve().parent / "assets"
LANG_KEY = "lang_select"


def pages() -> dict[str, list]:
    def page(fn, key: str, icon: str, default: bool = False):
        return st.Page(fn, title=t(f"page.{key}"), icon=icon, url_path=key, default=default)

    return {
        t("nav.monitor"): [
            page(overview.render, "overview", ":material/monitor_heart:", True),
            page(speed.render, "speed", ":material/speed:"),
            page(latency.render, "latency", ":material/timer:"),
            page(wifi.render, "wifi", ":material/wifi:"),
            page(devices.render, "devices", ":material/devices:"),
            page(dns.render, "dns", ":material/dns:"),
        ],
        t("nav.analyze"): [
            page(history.render, "history", ":material/history:"),
            page(experiments.render, "experiments", ":material/science:"),
            page(optimization.render, "optimization", ":material/tune:"),
            page(reports.render, "reports", ":material/picture_as_pdf:"),
        ],
        t("nav.understand"): [
            page(assistant.render, "assistant", ":material/support_agent:"),
            page(learn.render, "learn", ":material/school:"),
            page(settings.render, "settings", ":material/settings:"),
        ],
    }


def _on_lang() -> None:
    save_prefs(lang=st.session_state.get(LANG_KEY, "fr"))


def sidebar() -> None:
    with st.sidebar:
        st.caption(t("app.version", v=__version__))
        st.selectbox(t("app.language"), list(LANGS), key=LANG_KEY, format_func=lambda k: NAMES[k],
                     on_change=_on_lang)
        st.toggle(t("app.dark"), key=theme.TOGGLE_KEY, on_change=theme.on_toggle, help=t("app.dark_help"))
        if st.button(t("app.reload"), icon=":material/refresh:", width="stretch", help=t("app.reload_help")):
            st.rerun()
        st.toggle(t("app.show_ssid"), key=ui.SHOW_SSID_KEY, value=False, help=t("app.show_ssid_help"))
        with st.expander(t("app.run"), icon=":material/play_arrow:"):
            with st.form("run_form"):
                profile = st.radio(t("app.profile"), ["quick", "full"], horizontal=True, help=t("app.profile_help"),
                                   format_func=lambda k: t(f"app.profile.{k}"))
                label = st.text_input(t("col.label"), value="baseline", max_chars=40, help=t("app.label_help"))
                modules = st.multiselect(t("app.modules"), MODULE_ORDER, default=MODULE_ORDER,
                                         format_func=lambda m: t(f"mod.{m}"))
                go = st.form_submit_button(t("app.start"), type="primary", width="stretch")
            st.caption(t("app.run_caption"))
        st.markdown(f'<div class="wd-ro"><b>🔒 {t("app.ro_title")}</b><span>{t("app.ro_text")}</span></div>',
                    unsafe_allow_html=True)
        st.caption(t("app.data", path=str(db_path())))
    if go:
        _run(profile, label.strip(), modules)


def _run(profile: str, label: str, modules: list[str]) -> None:
    if not actions.valid_label(label):
        st.error(t("app.bad_label"))
        return
    if not modules:
        st.error(t("app.no_module"))
        return
    with st.status(t("app.running", profile=t(f"app.profile.{profile}"), n=len(modules)), expanded=True) as status:
        try:
            run_id, report = actions.run_and_store(profile, label, modules,
                                                   progress=lambda name, desc: st.write(f"**{t(f'mod.{name}')}**"))
        except actions.Busy:
            status.update(label=t("app.busy"), state="error")
            return
        except Exception as e:  # surface, never crash the app
            status.update(label=t("app.failed", error=f"{type(e).__name__}: {e}"), state="error")
            return
        status.update(label=t("app.done", id=run_id, report=report.name), state="complete", expanded=False)
    st.toast(t("app.saved", id=run_id), icon="✅")


def main() -> None:
    lang = set_lang(load_prefs().lang)
    st.session_state[LANG_KEY] = lang
    st.set_page_config(page_title="WiFi Doctor", page_icon="📶", layout="wide")
    setup_logging(False)
    # Navigation first: applying the theme may restart this run, and a page requested by its
    # address would then be lost and replaced by the default page.
    page = st.navigation(pages(), expanded=True)  # no built-in English "View more" link
    mode = theme.apply(rtl=lang == "ar")
    st.logo(str(ASSETS / f"logo-{mode}.svg"), size="large", icon_image=str(ASSETS / "icon.svg"))
    sidebar()
    try:
        page.run()
    except Exception as e:  # last-resort guard: show a readable error, keep the app alive
        st.error(t("app.page_error", error=f"{type(e).__name__}: {e}"))


main()
