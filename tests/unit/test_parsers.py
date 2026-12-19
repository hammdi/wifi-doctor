import pytest

from tests.conftest import fx
from wifi_doctor.collectors.dig import parse_dig
from wifi_doctor.collectors.netinfo import (cidr_from, parse_arp, parse_dnssd_service_types, parse_fping_alive,
                                            parse_netstat_iface, parse_netstat_tcp, parse_route_get,
                                            parse_scutil_dns)
from wifi_doctor.collectors.networkquality import nq_command, parse_networkquality, rpm_to_ms
from wifi_doctor.collectors.ping import parse_ping, ping_command
from wifi_doctor.collectors.system_profiler import parse_channel, parse_system_profiler
from wifi_doctor.collectors.traceroute import parse_traceroute, persistent_increases
from wifi_doctor.collectors.wdutil import parse_wdutil_info


class TestPing:
    def test_ok(self):
        p = parse_ping(fx("ping_ok.txt"))
        assert (p.sent, p.received, p.loss_pct) == (5, 5, 0)
        assert p.rtts == [5.0, 7.0, 6.0, 4.0, 8.0]
        assert p.target == "1.1.1.1" and p.has_summary

    def test_loss_and_duplicates(self):
        p = parse_ping(fx("ping_loss.txt"))
        assert p.sent == 5 and p.received == 3
        assert p.loss_pct == pytest.approx(40)
        assert p.rtts == [2.5, 3.5, 2.0]  # DUP ignored
        assert p.timeouts == [1, 3]

    def test_late_replies_count_as_received(self):
        p = parse_ping(fx("ping_sigint_late.txt"))
        assert p.timeouts == []
        assert p.rtts == [20.0, 350.0, 300.0, 250.0]
        assert p.sent == 4  # in-flight packet at SIGINT ignored
        assert p.loss_pct == 0

    def test_unreachable(self):
        p = parse_ping(fx("ping_unreachable.txt"))
        assert p.received == 0 and p.loss_pct == 100 and p.rtts == []

    def test_no_summary(self):
        p = parse_ping("64 bytes from 1.1.1.1: icmp_seq=0 ttl=56 time=5.0 ms\nRequest timeout for icmp_seq 1\n")
        assert (p.sent, p.received, p.has_summary) == (2, 1, False)

    def test_command(self):
        assert ping_command("1.1.1.1", 10, 0.2) == ["ping", "-n", "-i", "0.2", "-W", "1000", "-c", "10", "1.1.1.1"]
        assert "-c" not in ping_command("1.1.1.1", None)


class TestNetworkQuality:
    def test_parse(self):
        r = parse_networkquality(fx("networkquality_seq.json"))
        assert r.dl_mbps == pytest.approx(46.97, abs=0.01)
        assert r.ul_mbps == pytest.approx(21.83, abs=0.01)
        assert r.ul_rpm == pytest.approx(17.63, abs=0.01)
        assert r.base_rtt_ms == pytest.approx(28.6, abs=0.1)
        assert r.loaded_ul_rtt_ms is not None and r.loaded_ul_rtt_ms > r.base_rtt_ms
        assert r.error is None

    def test_invalid(self):
        assert parse_networkquality("not json").error

    def test_helpers(self):
        assert rpm_to_ms(60) == 1000
        assert "-u" in nq_command("en0", download=True, upload=False)
        assert "-d" in nq_command("en0", download=False, upload=True)
        assert nq_command(None)[-1] == "-s"


class TestSystemProfiler:
    def test_current_network(self):
        s = parse_system_profiler(fx("system_profiler.json"), "en0")
        assert s.connected and s.ssid == "Net2-5G"
        assert (s.channel.number, s.channel.band, s.channel.width_mhz) == (36, "5", 80)
        assert (s.rssi_dbm, s.noise_dbm, s.snr_db) == (-52, -94, 42)
        assert s.tx_rate_mbps == 300 and s.mcs == 15
        assert s.security == "wpa2 personal"
        assert len(s.neighbours) == 15
        assert any(c.band == "2.4" for c in s.supported_channels)

    def test_channel_parse(self):
        c = parse_channel("6 (2GHz, 40MHz)")
        assert (c.number, c.band, c.width_mhz) == (6, "2.4", 40)
        assert parse_channel("149 (5GHz)").width_mhz == 20
        assert parse_channel("garbage") is None

    def test_bad_json(self):
        assert parse_system_profiler("{}").error


class TestDig:
    def test_ok(self):
        r = parse_dig(fx("dig_ok.txt"), "192.168.100.1", "example.com")
        assert r.ok and r.status == "NOERROR" and r.query_ms == 36 and r.answers == 2

    def test_random_name_answer(self):
        # example.com now answers random names via a wildcard (NOERROR); still uncached per name
        r = parse_dig(fx("dig_nxdomain.txt"))
        assert r.status == "NOERROR" and r.ok

    def test_nxdomain_is_a_valid_answer(self):
        r = parse_dig(fx("dig_ok.txt").replace("NOERROR", "NXDOMAIN"))
        assert r.status == "NXDOMAIN" and r.ok

    def test_servfail_is_failure(self):
        assert not parse_dig(fx("dig_ok.txt").replace("NOERROR", "SERVFAIL")).ok

    def test_timeout(self):
        r = parse_dig(fx("dig_timeout.txt"))
        assert not r.ok and r.error == "timeout"


class TestTraceroute:
    def test_parse_with_continuation_lines(self):
        hops = parse_traceroute(fx("traceroute.txt"))
        assert len(hops) == 11
        assert hops[0].ips == ["192.168.100.1"] and len(hops[0].rtts) == 3
        assert hops[4].lost == 3 and hops[4].ips == []
        assert hops[5].ips == ["4.2.2.3", "4.2.2.4"] and len(hops[5].rtts) == 3
        assert len(hops[8].ips) == 3
        assert hops[-1].ips == ["8.8.8.8"]
        assert hops[2].private and not hops[1].private

    def test_persistent_increase_ignores_slow_intermediate_hop(self):
        hops = parse_traceroute(fx("traceroute.txt"))
        inc = dict(persistent_increases(hops))
        # the 23.7 ms probe at hop 9 is not attributed; the big step is at hop 6
        biggest = max(inc, key=inc.get)
        assert biggest == 6
        assert sum(inc.values()) == pytest.approx(hops[-1].median_ms, abs=0.6)


class TestNetinfo:
    def test_route(self):
        assert parse_route_get(fx("route_get.txt")) == {"destination": "default", "gateway": "192.168.100.1",
                                                        "interface": "en0"}

    def test_scutil(self):
        assert parse_scutil_dns(fx("scutil_dns.txt")) == ["192.168.100.1"]

    def test_netstat_iface(self):
        c = parse_netstat_iface(fx("netstat_iface.txt"), "en0")
        assert c is not None and c.ibytes > 0 and c.ierrs == 0

    def test_netstat_tcp_zero(self):
        assert parse_netstat_tcp(fx("netstat_tcp_zero.txt")) == (0, 0)

    def test_arp_filters(self):
        pairs = parse_arp(fx("arp.txt"), "en0")
        assert [ip for ip, _ in pairs] == ["192.168.100.1", "192.168.100.5", "192.168.100.7"]

    def test_fping_and_dnssd(self):
        assert parse_fping_alive(fx("fping.txt"))[0] == "192.168.100.1"
        assert parse_dnssd_service_types(fx("dnssd.txt")) == ["_smb._tcp", "_airplay._tcp", "_sleep-proxy._udp"]

    def test_cidr(self):
        assert cidr_from("192.168.100.21", "255.255.255.0") == "192.168.100.0/24"
        assert cidr_from("x", "y") is None


class TestWdutil:
    def test_whitelisted_fields_only(self):
        w = parse_wdutil_info(fx("wdutil_info.txt"))
        assert w.found_wifi_section
        assert (w.rssi_dbm, w.noise_dbm, w.cca_pct, w.tx_rate_mbps) == (-57, -93, 31, 400)
        assert (w.mcs, w.nss, w.guard_interval_ns) == (9, 2, 800)
        assert w.channel == "5g36/80" and w.phy_mode == "11ac"
        assert not hasattr(w, "ssid")

    def test_not_wdutil(self):
        assert not parse_wdutil_info("hello").found_wifi_section
