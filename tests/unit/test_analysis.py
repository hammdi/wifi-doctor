from wifi_doctor.analysis import analyze, bottlenecks
from wifi_doctor.core.models import Dimension, ModuleResult, NetworkContext, RunResult, Severity, Status


def make_run(**modules: ModuleResult) -> RunResult:
    return RunResult("t", "test", NetworkContext(dns_servers=["192.168.100.1"]), modules=dict(modules))


def wifi(rssi=-55, snr=38, rate=300.0, overlap=0, band="5", sd=1.0):
    m = ModuleResult("wifi")
    m.add("rssi_dbm", rssi, "dBm", samples=[rssi] * 5)
    m.add("snr_db", snr, "dB")
    m.add("rssi_stdev_db", sd, "dB")
    m.add("tx_rate_mbps", rate, "Mbps")
    m.add("band", band)
    m.add("channel", 36)
    m.add("overlapping_networks", overlap, status=Status.ESTIMATED)
    m.facts["blocks_5g_80"] = {"36": {"networks": 2, "dfs": False}, "149": {"networks": 0, "dfs": False}}
    return m


def gateway(med=3.0, jit=1.0, spikes=0.0, loss=0.0):
    m = ModuleResult("gateway")
    for k, v in (("rtt_median_ms", med), ("jitter_ms", jit), ("spike_pct", spikes), ("loss_pct", loss)):
        m.add(k, v, target="gateway")
    return m


def speed(dl=46.0, ul=20.0, cv=3.0, inc_dl=10.0, inc_ul=10.0, gw_inc_ul=0.0):
    m = ModuleResult("speed")
    m.add("download_mbps", dl, "Mbps", samples=[dl] * 3)
    m.add("upload_mbps", ul, "Mbps", samples=[ul] * 3)
    m.add("download_cv_pct", cv, "%")
    m.add("idle_rtt_ms", 6.0, target="internet")
    m.add("latency_increase_dl_ms", inc_dl, target="internet")
    m.add("latency_increase_ul_ms", inc_ul, target="internet")
    m.add("latency_increase_ul_ms", gw_inc_ul, target="gateway")
    m.add("latency_increase_dl_ms", 0.0, target="gateway")
    return m


def codes(run):
    return {i.code: i for i in analyze(run)}


def test_healthy_network_has_only_info():
    issues = analyze(make_run(wifi=wifi(), gateway=gateway(), speed=speed()))
    assert all(i.severity == Severity.INFO for i in issues)
    assert {i.code for i in issues} == {"isp.throughput_ceiling"}


def test_weak_signal():
    c = codes(make_run(wifi=wifi(rssi=-78, snr=15)))
    assert c["wifi.weak_signal"].severity == Severity.HIGH
    assert c["wifi.weak_signal"].evidence[0].value == -78


def test_upload_bufferbloat_localised_to_wan():
    c = codes(make_run(speed=speed(inc_ul=1500, gw_inc_ul=2)))
    i = c["load.bufferbloat_ul"]
    assert i.severity == Severity.CRITICAL and i.dimension == Dimension.LATENCY_UNDER_LOAD
    assert "WAN" in i.probable_cause and i.confidence == "high"
    assert "%" not in i.expected_benefit  # no invented percentages


def test_bufferbloat_localised_to_lan_when_gateway_rises():
    i = codes(make_run(speed=speed(inc_ul=300, gw_inc_ul=250)))["load.bufferbloat_ul"]
    assert "local side" in i.probable_cause


def test_small_increase_not_flagged():
    assert "load.bufferbloat_dl" not in codes(make_run(speed=speed(inc_dl=20)))


def test_throughput_ceiling_vs_wifi_limit():
    c = codes(make_run(wifi=wifi(rate=300), speed=speed(dl=46)))
    assert "isp.throughput_ceiling" in c and "wifi.link_limits_throughput" not in c
    assert c["isp.throughput_ceiling"].confidence == "medium"  # plateau (low CV)
    c2 = codes(make_run(wifi=wifi(rate=86), speed=speed(dl=60)))
    assert "wifi.link_limits_throughput" in c2 and "isp.throughput_ceiling" not in c2


def test_channel_overlap_low_confidence_and_suggests_blocks():
    i = codes(make_run(wifi=wifi(overlap=3)))["wifi.channel_overlap"]
    assert i.severity == Severity.MEDIUM and i.confidence == "low"
    assert "149–161: 0" in i.recommendation


def test_channel_overlap_capped_when_local_link_is_healthy():
    i = codes(make_run(wifi=wifi(overlap=3), gateway=gateway()))["wifi.channel_overlap"]
    assert i.severity == Severity.LOW and "no measurable effect" in i.probable_cause


def test_gateway_loss_and_latency():
    c = codes(make_run(wifi=wifi(), gateway=gateway(med=35, loss=4)))
    assert c["local.gateway_latency"].severity == Severity.HIGH
    assert c["local.gateway_loss"].severity == Severity.HIGH


def test_internet_loss_requires_two_targets_and_clean_gateway():
    lat = ModuleResult("latency")
    lat.add("loss_pct", 5.0, target="1.1.1.1")
    lat.add("loss_pct", 0.0, target="8.8.8.8")
    assert "internet.packet_loss" not in codes(make_run(latency=lat, gateway=gateway()))
    lat.add("loss_pct", 2.0, target="9.9.9.9")
    assert codes(make_run(latency=lat, gateway=gateway()))["internet.packet_loss"].severity == Severity.HIGH
    assert "internet.packet_loss" not in codes(make_run(latency=lat, gateway=gateway(loss=2)))


def test_dns_proxy_overhead():
    dns = ModuleResult("dns")
    dns.facts.update(system_resolvers=["192.168.100.1"], resolvers=["192.168.100.1", "1.1.1.1"])
    dns.add("dns_cached_median_ms", 30.0, target="192.168.100.1")
    dns.add("dns_failure_pct", 0.0, target="192.168.100.1")
    dns.add("dns_uncached_median_ms", 60.0, target="192.168.100.1")
    dns.add("dns_cached_median_ms", 5.0, target="1.1.1.1")
    c = codes(make_run(dns=dns, gateway=gateway()))
    assert c["dns.proxy_overhead"].severity == Severity.LOW
    assert "never changes DNS" in c["dns.proxy_overhead"].recommendation


def test_unavailable_metrics_never_used_as_evidence():
    w = wifi()
    w.measurements = [m for m in w.measurements if m.metric != "rssi_dbm"]
    w.unavailable("rssi_dbm", "x")
    assert "wifi.weak_signal" not in codes(make_run(wifi=w))


def test_bottlenecks_per_dimension():
    run = make_run(wifi=wifi(), gateway=gateway(), speed=speed(inc_ul=500))
    b = bottlenecks(analyze(run))
    assert b[Dimension.LATENCY_UNDER_LOAD].code == "load.bufferbloat_ul"
    assert b[Dimension.DNS] is None


def test_broken_rule_does_not_hide_others():
    def boom(v, t):
        raise RuntimeError

    from wifi_doctor.analysis.rules import weak_signal
    issues = analyze(make_run(wifi=wifi(rssi=-80)), rules=[boom, weak_signal])
    assert [i.code for i in issues] == ["wifi.weak_signal"]


def speed_nq(rpm_ul=18.0, base=27.0, tcp_inc_ul=2.0, icmp_inc_ul=0.5, cf=None, dl=46.0, loss_ul=10.0, gw_loss=0.0):
    m = speed(dl=dl, inc_ul=icmp_inc_ul)
    m.add("ul_responsiveness_rpm", rpm_ul, "RPM")
    m.add("base_rtt_ms", base, "ms")
    m.add("new_conn_increase_ul_ms", tcp_inc_ul, "ms")
    m.add("network_increase_ul_ms", max(tcp_inc_ul, icmp_inc_ul), "ms", status=Status.ESTIMATED)
    m.add("network_increase_dl_ms", 1.0, "ms", status=Status.ESTIMATED)
    m.add("loaded_ul_loss_pct", loss_ul, "%", target="internet")
    m.add("loaded_ul_loss_pct", gw_loss, "%", target="gateway")
    if cf is not None:
        m.add("cf_single_stream_mbps", cf, "Mbps")
    return m


def test_low_rpm_without_network_queueing_is_explained_not_blamed_on_router():
    c = codes(make_run(speed=speed_nq()))
    assert "load.inflow_latency_ul" in c and "load.bufferbloat_ul" not in c
    assert c["load.inflow_latency_ul"].severity == Severity.INFO


def test_ranking_weighs_confidence_and_puts_throughput_first_on_ties():
    from wifi_doctor.analysis import ranked_bottlenecks
    lat = ModuleResult("latency")
    lat.add("loss_pct", 0.0, target="1.1.1.1")
    ranked = ranked_bottlenecks(analyze(make_run(wifi=wifi(rate=300), gateway=gateway(), latency=lat,
                                                 speed=speed_nq(cf=90.0, dl=46.0))))
    order = [i.code for i in ranked]
    assert order[0] == "load.loss_ul"  # the only finding above INFO
    assert order.index("isp.throughput_ceiling") < order.index("isp.short_transfer_burst")  # confidence breaks ties
    assert "isp.path_dependent_throughput" not in order and "load.inflow_latency_ul" not in order


def test_network_queueing_from_handshakes_triggers_bufferbloat():
    c = codes(make_run(speed=speed_nq(tcp_inc_ul=250, icmp_inc_ul=1)))
    assert c["load.bufferbloat_ul"].severity == Severity.HIGH
    assert "load.inflow_latency_ul" not in c


def test_loss_under_load_only_when_local_and_idle_are_clean():
    lat = ModuleResult("latency")
    lat.add("loss_pct", 0.0, target="1.1.1.1")
    assert codes(make_run(speed=speed_nq(), latency=lat))["load.loss_ul"].confidence == "low"
    assert "load.loss_ul" not in codes(make_run(speed=speed_nq(gw_loss=5.0), latency=lat))
    assert "load.loss_ul" not in codes(make_run(speed=speed_nq(loss_ul=1.0), latency=lat))


# --- M1: a short transfer is never evidence of server-dependent throughput --------------------

def test_m1_short_transfer_never_concludes_server_dependence():
    """Regression for the false v0.1/v0.2 conclusion: a 25 MB single-stream burst at ~90 Mbps next to a
    ~46 Mbps sustained multi-stream result was read as 'download depends on the server'."""
    for cf in (48.0, 60.0, 90.0, 120.0, 500.0):
        c = codes(make_run(wifi=wifi(rate=300), speed=speed_nq(cf=cf, dl=46.0)))
        assert "isp.path_dependent_throughput" not in c, cf
        # the sustained figure keeps describing the line, whatever the short transfer did
        assert "isp.throughput_ceiling" in c, cf


def test_m1_burst_is_an_informational_low_confidence_observation():
    c = codes(make_run(wifi=wifi(rate=300), speed=speed_nq(cf=90.0, dl=46.0)))
    burst = c["isp.short_transfer_burst"]
    assert burst.severity == Severity.INFO and burst.confidence == "low"
    assert "not sustained" in burst.probable_cause or "burst" in burst.probable_cause.lower()
    # below the 1.25x ratio there is nothing to explain
    assert "isp.short_transfer_burst" not in codes(make_run(wifi=wifi(rate=300), speed=speed_nq(cf=48.0, dl=46.0)))


def test_m1_short_transfer_is_never_the_download_figure():
    from wifi_doctor.reporting.analytics import KEY_METRICS
    dl = next(k for k in KEY_METRICS if k.key == "dl_apple")
    assert dl.metric == "download_mbps"  # the multi-stream sustained metric, never cf_single_stream_mbps


def test_m1_retired_code_from_old_runs_is_under_review():
    from wifi_doctor.analysis.recommendations import is_confirmed, solutions
    from wifi_doctor.analysis.rules import RETIRED
    from wifi_doctor.core.models import Confidence, Issue
    assert "isp.path_dependent_throughput" in RETIRED
    old = Issue("isp.path_dependent_throughput", "Download speed depends on the path/server",
                Dimension.THROUGHPUT, Severity.LOW, [], "old cause", Confidence.MEDIUM, "old action", "old benefit")
    assert not is_confirmed(old, consistency=1.0, runs=10)
    assert all(s.issue.code != old.code for s in solutions([old]))


def test_dns_slower_upstream():
    dns = ModuleResult("dns")
    dns.facts.update(system_resolvers=["192.168.100.1"], resolvers=["192.168.100.1", "1.1.1.1"])
    dns.add("dns_uncached_median_ms", 36.5, target="192.168.100.1")
    dns.add("dns_cached_median_ms", 3.0, target="192.168.100.1")
    dns.add("dns_uncached_median_ms", 6.0, target="1.1.1.1")
    dns.add("dns_cached_median_ms", 5.0, target="1.1.1.1")
    c = codes(make_run(dns=dns, gateway=gateway()))
    assert c["dns.slower_upstream"].severity == Severity.LOW and "dns.proxy_overhead" not in c
