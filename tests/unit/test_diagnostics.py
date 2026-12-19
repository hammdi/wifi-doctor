"""Each diagnostic module runs independently against a fake runner."""

import pytest

from tests.conftest import FakeRunner, cmd, fx
from wifi_doctor.core.models import NetworkContext, Status
from wifi_doctor.core.runner import CommandResult
from wifi_doctor.diagnostics.context import discover_context
from wifi_doctor.diagnostics.devices import DevicesDiagnostic
from wifi_doctor.diagnostics.dns import DnsDiagnostic
from wifi_doctor.diagnostics.gateway import GatewayDiagnostic
from wifi_doctor.diagnostics.interface import InterfaceDiagnostic
from wifi_doctor.diagnostics.latency import LatencyDiagnostic
from wifi_doctor.diagnostics.privileged import import_wdutil
from wifi_doctor.diagnostics.speed import SpeedDiagnostic, bufferbloat_grade
from wifi_doctor.diagnostics.traceroute import TracerouteDiagnostic
from wifi_doctor.diagnostics.wifi import WifiDiagnostic


def test_context_discovery(runner):
    c = discover_context(runner)
    assert (c.interface, c.gateway, c.cidr) == ("en0", "192.168.100.1", "192.168.100.0/24")
    assert c.dns_servers == ["192.168.100.1"] and c.is_wifi and c.ssid == "Net2-5G"


def test_latency(ctx, runner, fast_profile):
    r = LatencyDiagnostic().run(ctx, runner, fast_profile)
    m = r.get("rtt_median_ms", "1.1.1.1")
    assert m.value == 6.0 and m.n == 5 and m.samples == [5, 7, 6, 4, 8] and m.status == Status.MEASURED
    assert r.value("loss_pct", "8.8.8.8") == 0
    assert r.value("jitter_ms", "1.1.1.1") == pytest.approx(2.25)  # |7-5|,|6-7|,|4-6|,|8-4| / 4
    assert r.finished_at is not None


def test_gateway_with_loss(ctx, fast_profile):
    fr = FakeRunner([(cmd("ping"), fx("ping_loss.txt"))])
    r = GatewayDiagnostic().run(ctx, fr, fast_profile)
    assert r.value("loss_pct", "gateway") == pytest.approx(40)
    assert r.value("rtt_median_ms", "gateway") == 2.5


def test_gateway_unavailable_without_route(fast_profile):
    r = GatewayDiagnostic().run(NetworkContext(), FakeRunner([]), fast_profile)
    assert r.measurements[0].status == Status.UNAVAILABLE and r.errors


def test_dns(ctx, runner, fast_profile):
    r = DnsDiagnostic().run(ctx, runner, fast_profile)
    assert r.value("dns_failure_pct", "192.168.100.1") == 0
    assert r.value("dns_cached_median_ms", "192.168.100.1") == 36
    assert r.get("dns_uncached_median_ms", "1.1.1.1").n == 2
    assert r.facts["resolvers"] == ["192.168.100.1", "1.1.1.1"]
    uncached = [c for c in runner.calls if c[0] == "dig" and c[2].startswith("wd-")]
    assert len(uncached) == 4 and len({c[2] for c in uncached}) == 4  # random, never repeated


def test_dns_failures(ctx, fast_profile):
    fr = FakeRunner([(cmd("dig"), fx("dig_timeout.txt"))])
    r = DnsDiagnostic().run(ctx, fr, fast_profile)
    assert r.value("dns_failure_pct", "192.168.100.1") == 100
    assert r.get("dns_cached_median_ms", "192.168.100.1").status == Status.UNAVAILABLE


def test_traceroute(ctx, runner, fast_profile):
    r = TracerouteDiagnostic().run(ctx, runner, fast_profile)
    assert r.value("hop_count", "8.8.8.8") == 11
    assert r.get("largest_persistent_increase_ms", "8.8.8.8").status == Status.ESTIMATED
    assert r.facts["paths"]["8.8.8.8"]["silent_hops"] == [5, 8]


def test_wifi(ctx, runner, fast_profile):
    r = WifiDiagnostic(sleep=lambda s: None).run(ctx, runner, fast_profile)
    assert r.value("rssi_dbm") == -52 and r.value("snr_db") == 42
    assert r.get("rssi_dbm").samples == [-52, -52]
    assert r.value("tx_rate_mbps") == 300 and r.get("band").value == "5"
    assert r.get("overlapping_networks").status == Status.ESTIMATED
    assert r.value("overlapping_networks") == 1
    assert r.get("channel_utilisation_pct").status == Status.UNAVAILABLE


def test_wifi_not_connected(fast_profile):
    r = WifiDiagnostic(sleep=lambda s: None).run(NetworkContext(interface="en5"), FakeRunner([]), fast_profile)
    assert r.errors and r.measurements[0].status == Status.UNAVAILABLE


def test_devices_hash_macs(ctx, runner, fast_profile):
    r = DevicesDiagnostic(salt=b"s").run(ctx, runner, fast_profile)
    devs = {d["ip"]: d for d in r.facts["devices"]}
    assert set(devs) == {"192.168.100.1", "192.168.100.5", "192.168.100.7", "192.168.100.21", "192.168.100.30"}
    assert devs["192.168.100.21"]["is_self"] and devs["192.168.100.1"]["is_gateway"]
    assert r.value("devices_total") == 4
    assert r.value("devices_silent_to_ping") == 1  # .7 only in ARP
    assert devs["192.168.100.7"]["randomized_mac"] is True
    assert all(":" not in (d["mac_hash"] or "") for d in devs.values())
    assert r.value("bonjour_service_types") == 3


def test_interface_tcp_counters_unavailable(ctx, runner, fast_profile):
    r = InterfaceDiagnostic(sleep=lambda s: None).run(ctx, runner, fast_profile)
    assert r.value("in_errors_total") == 0
    assert r.value("errors_during_window") == 0
    assert r.get("tcp_retransmit_pct").status == Status.UNAVAILABLE


def test_speed_and_bufferbloat(ctx, runner, fast_profile):
    r = SpeedDiagnostic().run(ctx, runner, fast_profile)
    dl = r.get("download_mbps")
    assert dl.value == pytest.approx(46.97, abs=0.01) and dl.n == 2
    assert r.value("upload_mbps") == pytest.approx(21.83, abs=0.01)
    assert r.value("idle_rtt_ms", "internet") == 6
    assert r.value("loaded_ul_rtt_ms", "internet") == 275
    assert r.value("latency_increase_ul_ms", "internet") == 269
    assert r.value("latency_increase_ul_ms", "gateway") == 0
    assert r.get("bufferbloat_grade").value == "D"
    assert r.get("nq_idle_handshake_ms").value is not None
    assert r.get("new_conn_increase_dl_ms").n == 2
    assert r.value("network_increase_ul_ms") == max(269, r.value("new_conn_increase_ul_ms"))
    assert r.value("cf_single_stream_mbps") == pytest.approx(44.8)
    # verify the load test pings run alongside networkQuality without a count
    assert any(c[0] == "ping" and "-c" not in c for c in runner.calls)


def test_speed_handles_networkquality_failure(ctx, fast_profile):
    fr = FakeRunner([(cmd("networkQuality"), CommandResult(("networkQuality",), None, "", "", 1, "timeout")),
                     (cmd("ping"), fx("ping_ok.txt"))])
    r = SpeedDiagnostic().run(ctx, fr, fast_profile)
    assert r.get("download_mbps").status == Status.UNAVAILABLE
    assert r.errors


@pytest.mark.parametrize("inc,grade", [(2, "A+"), (20, "A"), (45, "B"), (150, "C"), (380, "D"), (3000, "F"),
                                       (None, None)])
def test_bufferbloat_grade(inc, grade):
    assert bufferbloat_grade(inc) == grade


def test_wdutil_import_drops_identifiers():
    r = import_wdutil(fx("wdutil_info.txt"), b"salt")
    assert r.value("cca_pct") == 31 and r.value("nss") == 2 and r.value("snr_db") == 36
    h = r.get("bssid_hash").value
    assert len(h) == 16 and ":" not in h
    dump = repr(r)
    assert "3c:00:00" not in dump and "Net2-5G" not in dump and "192.168.100.21" not in dump


def test_wdutil_import_rejects_garbage():
    r = import_wdutil("not wdutil", b"s")
    assert r.errors
