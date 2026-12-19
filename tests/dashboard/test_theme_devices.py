"""Dark/light theme (persistence, chart rendering, contrast), redesigned Overview and the
device management features (nicknames, forgetting local history, manual disconnect help)."""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from pathlib import Path

import plotly.graph_objects as go
import pytest
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from tests.dashboard.conftest import all_text, page_test
from wifi_doctor.core.config import db_path
from wifi_doctor.core.palette import SERIES, STATUS, TOKENS, contrast
from wifi_doctor.core.prefs import Preferences, load_prefs, prefs_path, save_prefs
from wifi_doctor.dashboard import data, theme
from wifi_doctor.reporting.analytics import ReportSpec, build_report_data
from wifi_doctor.reporting.pdf import render_pdf
from wifi_doctor.storage import Database

APP = Path(__file__).resolve().parents[2] / "wifi_doctor" / "dashboard" / "app.py"


# --- preferences & persistence ---------------------------------------------------------------

def test_prefs_roundtrip_and_validation(home):
    assert load_prefs().theme == "dark"  # default
    save_prefs(theme="light")
    assert load_prefs().theme == "light"
    save_prefs(theme="neon")  # invalid values are ignored
    assert load_prefs().theme == "light"
    save_prefs(plan_down_mbps="-5", router_model="x" * 500)
    p = load_prefs()
    assert p.plan_down_mbps is None and len(p.router_model) == 80
    prefs_path().write_text("{not json")
    assert load_prefs() == Preferences()
    assert not any("pass" in f or "secret" in f or "key" in f for f in Preferences.__dataclass_fields__)


def test_theme_toggle_persists_across_pages_and_restarts(populated):
    save_prefs(lang="en")
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception, at.exception
    toggle = next(t for t in at.sidebar.toggle if t.label == "Dark mode")
    assert toggle.value is True
    toggle.set_value(False).run()
    assert not at.exception
    assert json.loads(prefs_path().read_text())["theme"] == "light"
    assert theme.mode() == "light"
    # a new session (= app restart / other page load) starts from the stored preference
    at2 = AppTest.from_file(str(APP), default_timeout=30).run()
    assert next(t for t in at2.sidebar.toggle if t.label == "Dark mode").value is False
    next(t for t in at2.sidebar.toggle if t.label == "Dark mode").set_value(True).run()
    assert load_prefs().theme == "dark"


def test_streamlit_options_follow_mode():
    light, dark = theme.streamlit_options("light"), theme.streamlit_options("dark")
    assert light["theme.base"] == "light" and dark["theme.base"] == "dark"
    assert light["theme.backgroundColor"] == TOKENS["light"]["bg"]
    assert dark["theme.textColor"] == TOKENS["dark"]["text"]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_charts_adapt_to_theme(mode):
    fig = go.Figure(go.Scatter(x=[1, 2], y=[3, 4]))
    theme.style(fig, y_title="ms", m=mode)
    t = TOKENS[mode]
    assert fig.layout.font.color == t["text"]
    assert fig.layout.paper_bgcolor in ("rgba(0,0,0,0)", "rgba(0, 0, 0, 0)")
    assert fig.layout.yaxis.gridcolor == t["grid"]
    assert fig.layout.hoverlabel.bgcolor == t["surface"]
    assert theme.series(0, mode) == SERIES[mode][0]


def test_light_and_dark_charts_differ():
    a, b = go.Figure(), go.Figure()
    theme.style(a, m="light")
    theme.style(b, m="dark")
    assert a.layout.font.color != b.layout.font.color


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_text_and_status_colours_meet_wcag_aa(mode):
    t = TOKENS[mode]
    for bg in (t["bg"], t["surface"]):
        assert contrast(t["text"], bg) >= 4.5
        assert contrast(t["muted"], bg) >= 4.5
        for k, c in STATUS[mode].items():
            assert contrast(c, bg) >= 3.0, (mode, k)  # status marks are icons/labels, never text alone
    assert contrast(t["accent_text"], t["accent"]) >= 4.5


def test_css_uses_tokens_for_both_modes():
    for mode in ("light", "dark"):
        css = theme.css(mode)
        assert TOKENS[mode]["surface"] in css and "var(--wd-text)" in css


def test_pdf_is_white_whatever_the_dashboard_theme(populated):
    db = Database(db_path())
    at = datetime(2026, 12, 16, tzinfo=timezone.utc)
    try:
        save_prefs(theme="dark")
        dark = render_pdf(build_report_data(db, ReportSpec(run_ids=[1, 2]), generated_at=at, prefs=load_prefs()),
                          "WD-2026-0001")
        save_prefs(theme="light")
        light = render_pdf(build_report_data(db, ReportSpec(run_ids=[1, 2]), generated_at=at, prefs=load_prefs()),
                           "WD-2026-0001")
    finally:
        db.close()
    assert dark == light
    assert len(PdfReader(io.BytesIO(dark)).pages) >= 8


# --- overview ----------------------------------------------------------------------------------

def test_overview_has_stats_charts_and_solutions(populated):
    at = page_test("overview")
    assert not at.exception, at.exception
    text = all_text(at)
    assert "Network health by area" in text and "Performance trend" in text and "Solutions" in text
    assert len(at.get("plotly_chart")) >= 2
    # deltas are computed against the previous run that measured the metric
    deltas = [m.delta for m in at.metric if m.delta]
    assert deltas, "expected run-over-run deltas on KPI cards"


def test_overview_trend_metric_switch(populated):
    at = page_test("overview")
    at.segmented_control(key="ov_trend_metric").set_value("dns").run()
    assert not at.exception
    at.segmented_control(key="ov_trend_range").set_value("7d").run()
    assert not at.exception


# --- devices -----------------------------------------------------------------------------------

def test_device_nickname_and_forget(populated):
    run = data.latest_run("devices")
    df = data.devices_table(run)
    target = df[df["kind"] != "Router"].iloc[-1]
    data.set_nickname(target["device_id"], "Living-room TV")
    df2 = data.devices_table(run)
    assert "Living-room TV" in set(df2["name"])
    removed = data.forget_device(target["device_id"])
    assert removed >= 1
    after = data.device_sightings_df()
    ids = after["mac_hash"].fillna("ip:" + after["ip"])
    assert target["device_id"] not in set(ids)
    with data.open_db() as db:
        assert target["device_id"] not in db.device_nicknames()


def test_devices_page_forget_requires_confirmation(populated):
    at = page_test("devices")
    assert not at.exception, at.exception
    before = len(at.dataframe[0].value)
    btn = at.button(key="dev_forget")
    assert btn.disabled
    did = at.selectbox(key="dev_manage").value
    at.checkbox(key=f"dev_sure_{did}").check().run()
    at.button(key="dev_forget").click().run()
    assert not at.exception
    at = page_test("devices")
    assert len(at.dataframe[0].value) == before  # still on the network in that run…
    assert did not in set(data.device_sightings_df()["mac_hash"].fillna(""))  # …but its history is gone


def test_devices_page_disconnect_is_manual_only(populated):
    text = all_text(page_test("devices"))
    assert "cannot and will not disconnect" in text
    assert "Rollback" in text and "never asks for it" in text


def test_devices_filter_and_search(populated):
    at = page_test("devices")
    total = len(at.dataframe[0].value)
    at.segmented_control(key="dev_status").set_value("online").run()
    online = at.dataframe[0].value
    assert set(online["status"]) == {"Online — answered ping (confirmed)"} and len(online) < total
    at.segmented_control(key="dev_status").set_value("all").run()
    at.text_input(key="dev_q").input("192.168.100.1").run()
    assert all("192.168.100.1" in ip for ip in at.dataframe[0].value["ip"])
