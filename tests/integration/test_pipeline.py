"""End-to-end: engine + storage + report + CLI with a fake runner (no network)."""

from tests.conftest import FakeRunner, standard_handlers
from wifi_doctor import cli
from wifi_doctor.core.config import FULL
from wifi_doctor.engine import run_diagnostics


def test_engine_runs_all_modules_and_survives_a_crash(fast_profile, monkeypatch):
    from wifi_doctor.diagnostics import wifi as wifi_mod
    monkeypatch.setattr(wifi_mod.time, "sleep", lambda s: None)
    from wifi_doctor.diagnostics import interface as if_mod
    monkeypatch.setattr(if_mod.time, "sleep", lambda s: None)

    def broken(*a, **k):
        raise RuntimeError("boom")

    from wifi_doctor.diagnostics.traceroute import TracerouteDiagnostic
    monkeypatch.setattr(TracerouteDiagnostic, "run", broken)
    run = run_diagnostics(FakeRunner(standard_handlers()), fast_profile, b"salt", label="t")
    assert list(run.modules) == ["interface", "wifi", "gateway", "latency", "dns", "traceroute", "devices", "speed"]
    assert "module crashed" in run.modules["traceroute"].errors[0]
    codes = {i.code for i in run.issues}
    assert "load.bufferbloat_ul" in codes and "isp.throughput_ceiling" in codes


def test_cli_diagnose_report_history_compare(tmp_path, monkeypatch, capsys, fast_profile):
    monkeypatch.setenv("WIFI_DOCTOR_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("WIFI_DOCTOR_REPORTS", str(tmp_path / "reports"))
    monkeypatch.setattr(cli, "Runner", lambda: FakeRunner(standard_handlers()))
    monkeypatch.setitem(cli.PROFILES, "full", fast_profile)
    from wifi_doctor.diagnostics import interface as if_mod, wifi as wifi_mod
    monkeypatch.setattr(wifi_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(if_mod.time, "sleep", lambda s: None)

    assert cli.main(["diagnose", "--label", "baseline"]) == 0
    assert cli.main(["diagnose", "--label", "after", "--modules", "gateway,speed"]) == 0
    reports = list((tmp_path / "reports").glob("*.md"))
    assert len(reports) == 2
    text = reports[0].read_text()
    assert "most likely bottlenecks" in text and "Net2-5G" not in text  # SSID withheld by default
    assert "3c:00:00" not in text and "1e:00:00" not in text
    assert cli.main(["report", "1", "--show-ssid"]) == 0
    shown = [r for r in (tmp_path / "reports").glob("diagnostic-run1-*.md")][0].read_text()
    assert "**SSID:** Net2-5G" in shown
    log = (tmp_path / "data" / "logs" / "wifi-doctor.log").read_text()
    assert "Net2-5G" not in log and "1e:00:00" not in log
    assert cli.main(["history"]) == 0
    assert cli.main(["compare", "--baseline", "baseline", "--after", "after", "--name", "x"]) == 0
    out = capsys.readouterr().out
    assert "insufficient data" in out
    assert cli.main(["diagnose", "--modules", "nope"]) == 2


def test_cli_wdutil_import(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("WIFI_DOCTOR_HOME", str(tmp_path))
    from tests.conftest import FIXTURES
    assert cli.main(["wdutil-import", str(FIXTURES / "wdutil_info.txt")]) == 0
    out = capsys.readouterr().out
    assert "cca_pct" in out and "3c:00:00" not in out
    import sqlite3
    dump = "\n".join(sqlite3.connect(tmp_path / "wifi_doctor.sqlite3").iterdump())
    assert "3c:00:00:aa:bb:02" not in dump and "6a:00:00" not in dump


def test_full_profile_is_repeated():
    assert FULL.ping_count >= 100 and FULL.speed_rounds >= 3 and FULL.wifi_samples >= 5
