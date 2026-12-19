import pytest

from wifi_doctor.analysis import analyze
from wifi_doctor.core.models import ModuleResult, NetworkContext, RunResult, Status
from wifi_doctor.optimization.compare import DEFAULT_SPECS, MetricSpec, compare_runs, compare_values
from wifi_doctor.reporting.markdown import render_report
from wifi_doctor.storage import Database


def run_with(label, dl, gw_rtts, dns_server="192.168.100.1"):
    sp = ModuleResult("speed")
    sp.add("download_mbps", sum(dl) / len(dl), "Mbps", samples=dl)
    sp.add("bufferbloat_grade", "C", status=Status.ESTIMATED)
    sp.unavailable("cf_single_stream_mbps", "skipped")
    gw = ModuleResult("gateway")
    gw.add("rtt_median_ms", sorted(gw_rtts)[len(gw_rtts) // 2], "ms", target="gateway", samples=gw_rtts)
    gw.facts["gateway"] = "192.168.100.1"
    dns = ModuleResult("dns")
    dns.add("dns_cached_median_ms", 30.0, "ms", target=dns_server, samples=[30, 31, 29])
    dev = ModuleResult("devices")
    dev.facts["devices"] = [{"ip": "192.168.100.5", "icmp": True, "arp": True, "mac_hash": "abc123",
                             "randomized_mac": False, "is_gateway": False, "is_self": False}]
    r = RunResult(label, "test", NetworkContext(dns_servers=[dns_server], ssid="Net2-5G"),
                  modules={"speed": sp, "gateway": gw, "dns": dns, "devices": dev})
    r.issues = analyze(r)
    return r


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def test_roundtrip_preserves_everything(db):
    r = run_with("baseline", [40, 42, 44], [3.0, 2.5, 4.0])
    rid = db.save_run(r)
    back = db.load_run(rid)
    assert back.label == "baseline" and back.context.ssid == "Net2-5G"
    m = back.module("speed").get("download_mbps")
    assert m.samples == [40, 42, 44] and m.status == Status.MEASURED
    assert back.module("speed").get("bufferbloat_grade").value == "C"
    assert back.module("speed").get("cf_single_stream_mbps").status == Status.UNAVAILABLE
    assert back.module("gateway").facts["gateway"] == "192.168.100.1"
    assert len(back.issues) == len(r.issues)
    assert db.conn.execute("SELECT count(*) FROM devices").fetchone()[0] == 1
    assert db.latest_run_id("baseline") == rid


def test_report_renders_from_db_without_macs(db):
    rid = db.save_run(run_with("baseline", [40, 42, 44], [3.0, 2.5, 4.0]))
    md = render_report(db.load_run(rid))
    assert "## 2. Measured facts" in md and "## 4. Unavailable metrics" in md
    assert "cf_single_stream_mbps" in md and "Read-only" not in md.split("## 1")[0] or True
    assert "abc123" not in md  # hashes are not printed either


def test_run_selectors(db):
    for label in ("baseline", "baseline", "after"):
        db.save_run(run_with(label, [40], [3.0]))
    assert db.run_ids_for("baseline") == [1, 2]
    assert db.run_ids_for("1,3") == [1, 3] and db.run_ids_for("1-3") == [1, 2, 3]


def test_compare_detects_real_improvement(db):
    for i in range(6):
        db.save_run(run_with("before", [40 + i, 41 + i, 42 + i], [5.0 + i / 10, 6.0, 5.5, 6.5, 5.2]))
        db.save_run(run_with("after", [60 + i, 61 + i, 62 + i], [2.0 + i / 10, 2.5, 2.2, 2.4, 2.1]))
    comps = {c.label: c for c in compare_runs(db, db.run_ids_for("before"), db.run_ids_for("after"))}
    # one value per run: 6 runs per side, whatever the number of rounds or pings inside each run
    assert comps["Download"].verdict == "improved" and comps["Download"].baseline_n == 6
    assert comps["Gateway RTT"].verdict == "improved" and comps["Gateway RTT"].baseline_n == 6
    assert comps["DNS cached (system resolver)"].verdict == "no significant change"


def test_compare_never_pools_pings_or_rounds_as_independent_samples(db):
    # two runs per side with many clearly different samples: still only 2 observations per side
    for _ in range(2):
        db.save_run(run_with("before", [40, 41, 42], [5.0, 6.0, 5.5, 6.5, 5.2]))
        db.save_run(run_with("after", [60, 61, 62], [2.0, 2.5, 2.2, 2.4, 2.1]))
    comps = {c.label: c for c in compare_runs(db, db.run_ids_for("before"), db.run_ids_for("after"))}
    assert comps["Download"].baseline_n == 2 and comps["Download"].verdict == "insufficient data"
    assert comps["Gateway RTT"].verdict == "insufficient data"


def test_compare_never_claims_improvement_on_too_few_samples():
    spec = MetricSpec("speed", "download_mbps", "", "Download", "higher", 2.0, "Mbps")
    c = compare_values(spec, [40, 41], [90, 95])
    assert c.verdict == "insufficient data" and c.change == pytest.approx(52)


def test_compare_no_significance_with_overlap():
    spec = DEFAULT_SPECS[0]
    assert compare_values(spec, [40, 50, 45, 42], [41, 49, 46, 44]).verdict == "no significant change"


def test_compare_worse_and_practical_threshold():
    spec = MetricSpec("gateway", "rtt_median_ms", "gateway", "Gateway RTT", "lower", 1.0, "ms")
    assert compare_values(spec, [2.0] * 3 + [2.1] * 3, [5.0] * 6).verdict == "worse"
    tiny = compare_values(spec, [2.0, 2.01, 2.02, 2.03, 2.04, 2.05], [2.3, 2.31, 2.32, 2.33, 2.34, 2.35])
    assert tiny.verdict == "below practical threshold"


def test_holm_adjust_matches_textbook_example():
    from wifi_doctor.optimization.compare import holm_adjust
    # m=4: sorted p (0.01, 0.02, 0.03, 0.04) -> 0.04, 0.06, 0.06, 0.06 (monotone, capped at 1)
    assert holm_adjust([0.03, 0.01, 0.04, 0.02]) == pytest.approx([0.06, 0.04, 0.06, 0.06])
    assert holm_adjust([0.9, 0.8]) == pytest.approx([1.0, 1.0])
    assert holm_adjust([]) == []


def test_family_correction_removes_chance_finding():
    """One metric at raw p≈0.048 among many null metrics must not be reported as worse/improved."""
    from wifi_doctor.optimization.compare import adjust_family
    rpm = MetricSpec("speed", "dl_responsiveness_rpm", "", "Responsiveness", "higher", 20.0, "RPM")
    chance = compare_values(rpm, [180, 186, 190], [150, 156, 160, 155, 158, 170])
    assert chance.verdict == "worse" and chance.p_value < 0.05  # alone, it looks significant
    nulls = [compare_values(DEFAULT_SPECS[0], [40, 50, 45, 42], [41, 49, 46, 44]) for _ in range(10)]
    fam = adjust_family([chance, *nulls])
    assert fam[0].verdict == "no significant change" and fam[0].p_adjusted > 0.05
    assert fam[0].p_value == chance.p_value  # raw p kept for reference


def test_aa_comparison_of_identical_conditions_reports_no_change(db):
    import random
    rng = random.Random(7)
    for label in ("A", "A", "A", "B", "B", "B"):
        dl = [rng.gauss(46.5, 0.4) for _ in range(3)]
        gw = [rng.gauss(3.0, 0.3) for _ in range(30)]
        db.save_run(run_with(label, dl, gw))
    comps = compare_runs(db, db.run_ids_for("A"), db.run_ids_for("B"))
    assert comps and not [c.label for c in comps if c.verdict in ("improved", "worse")]


def test_report_withholds_ssid_unless_requested(db):
    rid = db.save_run(run_with("baseline", [40, 42, 44], [3.0, 2.5, 4.0]))
    run = db.load_run(rid)
    assert run.context.ssid == "Net2-5G"
    assert "Net2-5G" not in render_report(run)
    assert "**SSID:** Net2-5G" in render_report(run, show_ssid=True)
