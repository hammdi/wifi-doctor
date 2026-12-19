"""Manual `wdutil info` import: output variants, precise failure reasons, privacy, CCA state."""

import re
from datetime import timedelta

import pytest

from tests.conftest import fx
from wifi_doctor.analysis.cca import cca_state
from wifi_doctor.collectors.wdutil import PROBLEMS, decode, parse_wdutil_info, sanitized_copy
from wifi_doctor.core.config import data_dir, db_path
from wifi_doctor.core.models import NetworkContext, RunResult, utcnow
from wifi_doctor.core.prefs import Preferences, save_prefs
from wifi_doctor.diagnostics.privileged import import_wdutil
from wifi_doctor.i18n import LANGS, has
from wifi_doctor.optimization.plan import build_plan
from wifi_doctor.storage import Database

TEMPLATE = fx("wdutil_macos15_template.txt")
SALT = b"x" * 32


def check_radio(info):
    assert info.found_wifi_section and not info.problem
    assert (info.rssi_dbm, info.cca_pct, info.noise_dbm, info.tx_rate_mbps) == (-56, 18, -93, 650)
    assert (info.mcs, info.guard_interval_ns, info.nss) == (7, 800, 2)
    assert (info.channel, info.phy_mode, info.country) == ("5g36/80", "11ac", "US")


def test_macos15_template():
    info = parse_wdutil_info(TEMPLATE)
    check_radio(info)
    assert info.recognised_by == "heading" and info.op_mode == "STA" and info.bssid is None


@pytest.mark.parametrize("change", [
    lambda s: re.sub(r"(?m)^ +", "", s),                       # indentation lost by copy/paste
    lambda s: s.replace("\n", "\r\n"),
    lambda s: s.replace(" ", "\u00a0"),                        # rich-text copy
    lambda s: s.replace("—" * 68, "-" * 20),
    lambda s: s.replace("—" * 68 + "\n", ""),                  # rulers removed
    lambda s: s.replace("WIFI\n", "Wi-Fi\n"),
    lambda s: s.replace("WIFI\n", "=== WIFI ===\n"),
    lambda s: "\x1b[1m" + s + "\x1b[0m",
    lambda s: "\ufeffPassword:\n" + s,
    lambda s: re.sub(r" +: ", ": ", s),
    lambda s: s.replace("CCA  ", "cca  "),
])
def test_layout_variants(change):
    check_radio(parse_wdutil_info(change(TEMPLATE)))


def test_encodings():
    for enc in ("utf-8", "utf-8-sig", "utf-16"):
        check_radio(parse_wdutil_info(decode(TEMPLATE.encode(enc))))


def test_partial_paste_without_heading_needs_units():
    block = "RSSI : -56 dBm\nCCA : 18 %\nNoise : -93 dBm\nChannel : 5g36/80"
    info = parse_wdutil_info(block)
    assert info.recognised_by == "fields" and info.cca_pct == 18
    assert not parse_wdutil_info("RSSI : 12\nCCA : 18\nNoise : 4").found_wifi_section


def test_other_sections_never_leak():
    """AWDL and Bluetooth repeat labels such as Power, Op Mode or Channel."""
    text = TEMPLATE.replace("    Channel              : 5g36/80\n", "")
    assert parse_wdutil_info(text).channel is None


@pytest.mark.parametrize("line, why", [
    ("CCA                  : 5g36/80", "unit"), ("CCA                  : 80 MHz", "unit"),
    ("CCA                  : 650.0 Mbps", "unit"), ("CCA                  : 36", "unit"),
    ("CCA                  : 250 %", "range")])
def test_channel_width_and_rate_are_never_read_as_cca(line, why):
    info = parse_wdutil_info(TEMPLATE.replace("CCA                  : 18 %", line))
    assert info.cca_pct is None and info.invalid["cca_pct"] == why
    m = import_wdutil(TEMPLATE.replace("CCA                  : 18 %", line), SALT).get("cca_pct")
    assert not m.available and m.value is None


def test_missing_cca_line_is_unsupported_not_zero():
    text = TEMPLATE.replace("    CCA                  : 18 %\n", "")
    m = import_wdutil(text, SALT).get("cca_pct")
    assert not m.available and "no CCA line" in m.detail
    assert import_wdutil(TEMPLATE.replace(": 18 %", ": 0 %"), SALT).get("cca_pct").value == 0  # a real zero


@pytest.mark.parametrize("text, problem", [
    ("", "empty"), ("  \n ", "empty"), (fx("wdutil_usage.txt"), "usage"),
    ("Password:\nSorry, try again.\nsudo: 3 incorrect password attempts", "sudo"),
    ("sudo: a terminal is required to read the password", "sudo"),
    ("sudo wdutil info | .venv/bin/wifi-doctor wdutil-import -", "command_only"),
    ("  rssi_dbm             -56 dBm          measured\n  cca_pct   18 %  measured", "own_output"),
    ("hello world, this is not a capture at all, just some ordinary text pasted here", "no_section"),
    ("WIFI\n    Power                : Off [Off]\n", "wifi_off"),
    ("WIFI\n    Power                : On [On]\n    SSID                 : None\n", "not_associated")])
def test_failures_are_explained(text, problem):
    assert parse_wdutil_info(text).problem == problem
    mod = import_wdutil(text, SALT)
    assert mod.errors and mod.facts["problem"] == problem and not mod.get("cca_pct").available


def test_every_problem_has_a_message_in_every_language():
    assert all(has(f"wifi.err.{p}", lang) for p in PROBLEMS for lang in LANGS)


def test_sanitized_copy_is_a_whitelist():
    real = (TEMPLATE.replace("SSID                 : <redacted>", "SSID                 : MyHomeNet", 1)
            .replace("BSSID                : <redacted>", "BSSID                : aa:bb:cc:dd:ee:ff"))
    safe = sanitized_copy(real)
    check_radio(parse_wdutil_info(safe))  # still usable to test a future parser
    for secret in ("MyHomeNet", "aa:bb", "02:00", "192.0.2", "00000000-"):
        assert secret not in safe
    assert "BLUETOOTH" not in safe and "AWDL" not in safe


# --- storage, state and consumers -----------------------------------------------------------

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("WIFI_DOCTOR_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("WIFI_DOCTOR_REPORTS", str(tmp_path / "reports"))
    (tmp_path / "data").mkdir()
    return tmp_path


def _capture(cca: int | None, when=None, rid=1) -> RunResult:
    text = TEMPLATE.replace(": 18 %", f": {cca} %") if cca is not None else \
        TEMPLATE.replace("    CCA                  : 18 %\n", "")
    return RunResult(label="wdutil-import", profile="manual", context=NetworkContext(), run_id=rid,
                     modules={"wifi_privileged": import_wdutil(text, SALT)}, started_at=when or utcnow())


def test_import_stores_result_and_identifier_free_copy(home):
    from wifi_doctor.dashboard.actions import import_wdutil_text
    rid, _ = import_wdutil_text(TEMPLATE.encode("utf-16"))
    copy = data_dir() / "wdutil-captures" / f"run-{rid}.txt"
    assert copy.stat().st_mode & 0o077 == 0 and "02:00" not in copy.read_text()
    with_db = Database(db_path())
    assert [r.run_id for r in with_db.wdutil_imports()] == [rid]
    with_db.close()
    before = len(list(copy.parent.iterdir()))
    assert import_wdutil_text(fx("wdutil_usage.txt"))[0] == -1
    assert len(list(copy.parent.iterdir())) == before  # nothing is kept from a failed import


def test_cli_import_failure_stores_nothing_and_explains(home, capsys):
    from wifi_doctor.cli import main
    save_prefs(lang="fr")
    f = home / "x.txt"
    f.write_text(fx("wdutil_usage.txt"))
    assert main(["wdutil-import", str(f)]) == 1
    assert "sans `sudo`" in capsys.readouterr().err and not db_path().exists()
    f.write_text(TEMPLATE)
    assert main(["wdutil-import", str(f)]) == 0
    out = capsys.readouterr().out
    assert re.search(r"cca_pct\s+18(\.0)? ?%", out), out


def test_cca_states():
    now = utcnow()
    assert cca_state([]).state == "not_imported"
    assert cca_state([_capture(None)]).state == "unsupported"
    s = cca_state([_capture(40, now), _capture(20, now - timedelta(hours=1)), _capture(None)])
    assert s.state == "imported" and s.values == [20, 40] and s.median == 30 and not s.enough
    run = RunResult(label="x", profile="full", context=NetworkContext(), modules={}, started_at=now)
    assert cca_state([_capture(40, now - timedelta(days=30))], [run]).state == "not_imported"


def test_channel_change_needs_three_busy_captures():
    """Two high captures keep the step waiting; three open it; low ones close it."""
    def step(values):
        s = cca_state([_capture(v, rid=i) for i, v in enumerate(values)])
        return next(p for p in build_plan([], Preferences(), cca=s) if p.spec.key == "channel")
    assert step([80, 85]).status == "waiting"
    assert (step([80, 85, 90]).status, step([80, 85, 90]).evidence) == ("todo", "strong")
    assert step([10, 12, 9]).status == "not_needed"
