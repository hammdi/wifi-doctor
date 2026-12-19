"""Streamlit AppTest coverage for every dashboard page."""

import pytest

from tests.dashboard.conftest import DATA_PAGES, MAC_RE, PAGES, all_text, page_test


@pytest.mark.parametrize("page", DATA_PAGES)
def test_empty_database(home, page):
    at = page_test(page)
    assert not at.exception, at.exception
    assert "No stored measurements" in all_text(at)


@pytest.mark.parametrize("page", PAGES)
def test_populated_pages_render_without_errors_or_macs(populated, page):
    at = page_test(page)
    assert not at.exception, at.exception
    text = all_text(at)
    assert not MAC_RE.search(text), MAC_RE.search(text)
    assert "Net2-5G" not in text  # SSID hidden by default everywhere


def test_overview(populated):
    text = all_text(page_test("overview"))
    assert "Overall network health" in text
    assert "Download speed (sustained) — 47.0 Mbps" in text
    assert "In plain words" in text and "Most important findings" in text


def test_overview_with_missing_measurements(partial):
    at = page_test("overview")
    assert not at.exception
    text = all_text(at)
    assert "Download speed (sustained) — —" in text
    assert "Not measured in this run" in text
    assert "None: this value is unavailable" in text  # no invented confidence
    assert "Router latency — 6 ms" in all_text(page_test("latency"))


def test_overview_live_check_uses_engine_modules(populated, monkeypatch):
    from tests.conftest import FakeRunner, standard_handlers
    from wifi_doctor.dashboard.views import overview
    monkeypatch.setattr(overview, "Runner", lambda: FakeRunner(standard_handlers()))
    at = page_test("overview")
    at.button(key="live_now").click().run()
    assert not at.exception
    assert "Router latency (live) 6 ms" in all_text(at)


def test_speed_distinguishes_servers(populated):
    at = page_test("speed")
    text = all_text(at)
    assert "Sustained (multi-stream)" in text and "Short transfer (1 stream)" in text
    assert "Server dependence: **unavailable**" in text  # M1: never inferred from a short transfer
    assert "Test conditions" in text
    conditions = at.dataframe[-1].value
    assert len(conditions) == 6 and "Apple idle RTT (ms)" in conditions.columns and "Time of day" in conditions.columns


def test_latency_idle_vs_loaded_and_icmp_vs_app(populated):
    text = all_text(page_test("latency"))
    assert "Idle versus loaded" in text
    assert "Ping (ICMP) loss versus application traffic" in text
    assert "New-connection handshake increase during upload" in text


def test_wifi_ssid_privacy_toggle(populated):
    hidden = all_text(page_test("wifi"))
    assert "Net2-5G" not in hidden and "hidden" in hidden
    shown = all_text(page_test("wifi", show_ssid=True))
    assert "Net2-5G" in shown


def test_wifi_congestion_uses_cca_only_when_measured(populated):
    text = all_text(page_test("wifi"))
    assert "Channel utilisation (airtime) — 31 %" in text
    assert "Indicative only" in text


def test_wifi_unavailable_permissions(no_wifi):
    at = page_test("wifi")
    assert not at.exception
    text = all_text(at)
    assert "Wi-Fi data unavailable" in text
    assert "sudo wdutil info" in text  # manual path explained, never executed


def test_wifi_cca_unavailable_without_import(no_wifi):
    text = all_text(page_test("overview"))
    assert "Wi-Fi signal strength (RSSI) — —" in text


def test_devices_discovered_vs_inferred(populated):
    at = page_test("devices")
    table = at.dataframe[0].value
    assert set(table["status"]) == {"Online — answered ping (confirmed)", "ARP cache only — not confirmed (inferred)"}
    assert "inferred" in all_text(at).lower()
    assert table["runs_seen"].max() == 6
    assert table["presence_pct"].max() == 100.0


def test_dns(populated):
    at = page_test("dns")
    text = all_text(at)
    assert "192.168.100.1 (system)" in text
    assert "never changes DNS" in text


def test_history_filters_and_compare(populated):
    at = page_test("history")
    assert not at.exception
    at.selectbox(key="hist_metric").select_index(3).run()  # RTT to 1.1.1.1
    assert not at.exception
    text = all_text(at)
    assert "not tested for significance" in text


def test_experiments_default_comparison(populated):
    at = page_test("experiments")
    assert not at.exception
    table = at.dataframe[0].value
    assert {"Verdict", "p-value", "p (Holm)", "min. meaningful change", "Outcome"} <= set(table.columns)
    assert table["n (baseline)"].min() >= 3


def test_experiments_insufficient_data_is_not_no_improvement(populated):
    at = page_test("experiments")
    at.radio(key="exp_base_mode").set_value("runs").run()
    at.multiselect(key="exp_base_runs").set_value([1]).run()
    at.radio(key="exp_after_mode").set_value("runs").run()
    at.multiselect(key="exp_after_runs").set_value([4]).run()
    assert not at.exception
    table = at.dataframe[0].value
    assert "❔ insufficient data" in set(table["Verdict"])
    assert "insufficient data" in set(table["Outcome"])
    assert "not a negative result" in all_text(at)


def test_experiments_overlapping_groups_rejected(populated):
    at = page_test("experiments")
    at.radio(key="exp_after_mode").set_value("label").run()
    at.selectbox(key="exp_after_label").set_value("baseline").run()
    assert "share runs" in all_text(at)


def test_experiment_save(populated):
    at = page_test("experiments")
    at.text_input[0].input("channel test")
    at.text_area[0].input("moved router")
    next(b for b in at.button if b.label == "Save").click().run()
    assert not at.exception
    assert "Saved experiment #1." in all_text(at)
    from wifi_doctor.dashboard import data
    saved = data.experiments_df()
    assert saved.iloc[0]["name"] == "channel test" and saved.iloc[0]["baseline_label"] == "baseline"
