"""App entry point, actions, privacy/log sanitisation, read-only guarantees, CLI compatibility."""

import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.conftest import FakeRunner, fx, standard_handlers
from tests.dashboard.conftest import MAC_RE, PROFILE, all_text
from wifi_doctor import cli
from wifi_doctor.analysis import overall_health
from wifi_doctor.core.prefs import save_prefs
from wifi_doctor.dashboard import actions, data

APP = Path(__file__).resolve().parents[2] / "wifi_doctor" / "dashboard" / "app.py"
DASHBOARD_SRC = Path(__file__).resolve().parents[2] / "wifi_doctor" / "dashboard"


def test_app_defaults_to_french(populated):
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception, at.exception
    assert "Vue d'ensemble" in [t.value for t in at.title]
    assert any(t.label.startswith("Afficher le nom") for t in at.sidebar.toggle)


def test_app_entry_renders_overview_and_sidebar(populated):
    save_prefs(lang="en")
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception, at.exception
    assert "Overview" in [t.value for t in at.title]
    assert any(t.label.startswith("Show network name") for t in at.sidebar.toggle)
    log = (populated / "data" / "logs" / "wifi-doctor.log")
    if log.exists():
        content = log.read_text()
        assert not MAC_RE.search(content) and "Net2-5G" not in content


def test_app_run_diagnostic_from_sidebar(home, monkeypatch):
    monkeypatch.setattr(actions, "Runner", lambda: FakeRunner(standard_handlers()))
    monkeypatch.setitem(actions.PROFILES, "quick", PROFILE)
    save_prefs(lang="en")
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    start = [b for b in at.sidebar.button if b.label == "Start"] or [b for b in at.button if b.label == "Start"]
    start[0].click().run()
    assert not at.exception, at.exception
    assert len(data.runs_df()) == 1
    assert data.load_run(1).label == "baseline"
    log = (home / "data" / "logs" / "wifi-doctor.log").read_text()
    assert not MAC_RE.search(log) and "Net2-5G" not in log


def test_run_and_store_guards(home):
    with pytest.raises(ValueError):
        actions.run_and_store("quick", "bad label!", None, runner=FakeRunner(standard_handlers()))
    with pytest.raises(ValueError):
        actions.run_and_store("turbo", "ok", None, runner=FakeRunner(standard_handlers()))
    actions._LOCK.acquire()
    try:
        with pytest.raises(actions.Busy):
            actions.run_and_store("quick", "ok", ["gateway"], runner=FakeRunner(standard_handlers()))
    finally:
        actions._LOCK.release()
    rid, report = actions.run_and_store("quick", "ok", ["gateway"], runner=FakeRunner(standard_handlers()))
    assert rid == 1 and report.exists() and not MAC_RE.search(report.read_text())


def test_wdutil_paste_import_discards_identifiers(home):
    rid, _ = actions.import_wdutil_text(fx("wdutil_info.txt"))
    assert rid == 1
    import sqlite3
    dump = "\n".join(sqlite3.connect(home / "data" / "wifi_doctor.sqlite3").iterdump())
    assert not MAC_RE.search(dump) and "Net2-5G" not in dump and "192.168.100.21" not in dump
    assert actions.import_wdutil_text("garbage")[0] == -1


def test_dashboard_has_no_command_execution_or_config_changes():
    forbidden = re.compile(r"\bsubprocess\b|os\.system|Popen|networksetup|pfctl|ifconfig|scutil\s+--set|"
                           r"check_output|shell=True")
    for f in DASHBOARD_SRC.rglob("*.py"):
        assert not forbidden.search(f.read_text()), f
    # the only way the dashboard reaches system tools is the read-only Runner of the engine
    assert "from ..core.runner import Runner" in (DASHBOARD_SRC / "actions.py").read_text()


def test_streamlit_config_is_local_only():
    cfg = (Path(__file__).resolve().parents[2] / ".streamlit" / "config.toml").read_text()
    assert 'address = "localhost"' in cfg and "gatherUsageStats = false" in cfg
    cmd = cli.dashboard_command(8501)
    assert cmd[cmd.index("--server.address") + 1] == "localhost"
    assert cmd[cmd.index("--browser.gatherUsageStats") + 1] == "false"


def test_cli_still_works_and_dashboard_stop_without_pid(home, capsys):
    assert cli.main(["modules"]) == 0
    assert cli.main(["history"]) == 0
    assert cli.main(["dashboard", "--stop"]) == 1


def test_health_levels(populated):
    h = overall_health(data.latest_run())
    assert h.level in {"good", "good_unconfirmed", "fair", "poor"}
    assert overall_health(None).level == "unknown"


def test_history_system_dns_and_device_presence(populated):
    h = data.history_df("dns", "dns_cached_median_ms", "@system_dns")
    assert len(h) == 6 and set(h["target"]) == {"192.168.100.1"}
    pres = data.device_presence(data.device_sightings_df())
    assert pres["runs_seen"].max() == 6
    assert all(not MAC_RE.search(str(x)) for x in pres["device_id"])


def test_privacy_of_all_page_text_with_ssid_hidden(populated):
    from tests.dashboard.conftest import PAGES, page_test
    for p in PAGES:
        text = all_text(page_test(p))
        assert "Net2-5G" not in text, p


def test_cli_reanalyze_replaces_stored_issues(populated):
    from wifi_doctor.storage import Database
    db = Database(populated / "data" / "wifi_doctor.sqlite3")
    db.conn.execute("DELETE FROM issues WHERE run_id = 1")
    db.conn.commit()
    db.close()
    assert data.load_run(1).issues == []
    assert cli.main(["reanalyze", "1"]) == 0
    assert data.load_run(1).issues  # rules re-applied to the stored measurements
    assert cli.main(["reanalyze", "--all"]) == 0


def test_navigation_is_registered_before_the_theme_can_restart_the_run():
    """Otherwise a bookmarked page opens the Overview on a freshly started server."""
    import inspect

    from wifi_doctor.dashboard import app
    src = inspect.getsource(app.main)
    assert src.index("st.navigation(") < src.index("theme.apply(")
