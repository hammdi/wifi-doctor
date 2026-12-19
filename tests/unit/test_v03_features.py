"""v0.3: historical data compatibility (M1), time-of-day comparison (M2), optimisation plan,
experiment outcomes, explanations and thresholds."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime

import pytest

from tests.dashboard.conftest import home, populated  # noqa: F401  (shared fixtures)
from tests.unit.test_analysis import gateway, make_run, speed_nq, wifi
from wifi_doctor import cli
from wifi_doctor.analysis import analyze
from wifi_doctor.analysis.thresholds import DEFAULT, load_thresholds
from wifi_doctor.analysis.timeofday import compare_periods, min_p, period_of, split_runs
from wifi_doctor.core.config import db_path
from wifi_doctor.core.models import ModuleResult, NetworkContext, RunResult
from wifi_doctor.core.prefs import Preferences
from wifi_doctor.explain import QUESTIONS, TOPICS, explain, glossary, phy_vs_internet
from wifi_doctor.i18n import t
from wifi_doctor.optimization.compare import Comparison
from wifi_doctor.optimization.plan import STEPS, build_plan, outcome
from wifi_doctor.storage import Database

LOCAL = datetime.now().astimezone().tzinfo


def _at(hour: int, day: int = 16) -> datetime:
    return datetime(2026, 12, day, hour, 0, tzinfo=LOCAL)


# --- M1: historical data ----------------------------------------------------------------------

def _old_v02_database(path) -> None:
    """A database as written by v0.2: no params_json column, an issue from the retired rule."""
    db = Database(path)
    run = make_run(wifi=wifi(rate=300), speed=speed_nq(cf=90.0, dl=46.0))
    run.issues = analyze(run)
    db.save_run(run)
    db.close()
    con = sqlite3.connect(path)
    con.execute("DELETE FROM issues")
    con.execute("ALTER TABLE issues DROP COLUMN params_json")
    con.execute("INSERT INTO issues(run_id, code, title, dimension, severity, confidence, evidence_json, "
                "probable_cause, recommendation, expected_benefit, verify_with) VALUES "
                "(1, 'isp.path_dependent_throughput', 'Download speed depends on the path/server', "
                "'throughput', 2, 'medium', '[]', 'old cause', 'old action', 'old benefit', 'old verify')")
    con.commit()
    con.close()


def test_old_database_is_migrated_and_raw_data_preserved(home):
    _old_v02_database(db_path())
    db = Database(db_path())
    try:
        run = db.load_run(1)
        assert [i.code for i in run.issues] == ["isp.path_dependent_throughput"]
        assert run.issues[0].params == {}
        cf = run.module("speed").get("cf_single_stream_mbps")
        assert cf is not None and cf.value == 90.0  # raw measurement kept
    finally:
        db.close()


def test_reanalysis_replaces_the_retired_finding(home, capsys):
    _old_v02_database(db_path())
    assert cli.main(["reanalyze", "--all"]) == 0
    db = Database(db_path())
    try:
        codes = {i.code for i in db.load_run(1).issues}
    finally:
        db.close()
    assert "isp.path_dependent_throughput" not in codes
    assert "isp.short_transfer_burst" in codes and "isp.throughput_ceiling" in codes


def test_retired_finding_in_a_report_is_under_review(home):
    from wifi_doctor.core.models import utcnow
    from wifi_doctor.reporting.analytics import ReportSpec, build_report_data
    _old_v02_database(db_path())
    db = Database(db_path())
    try:
        d = build_report_data(db, ReportSpec(run_ids=[1], lang="en"), generated_at=utcnow(), prefs=Preferences())
    finally:
        db.close()
    assert [s.issue.code for s in d.under_review] == ["isp.path_dependent_throughput"]
    assert all(s.issue.code != "isp.path_dependent_throughput" for s in d.confirmed + d.suspected)


# --- M2: time of day ----------------------------------------------------------------------------

def _speed_run(when: datetime, dl: float, rtt: float = 5.0, rid: int = 0) -> RunResult:
    sp = ModuleResult("speed")
    sp.add("download_mbps", dl, "Mbps")
    sp.add("upload_mbps", 19.0, "Mbps")
    lat = ModuleResult("latency")
    lat.add("rtt_median_ms", rtt, "ms", target="1.1.1.1")
    r = RunResult("m2", "full", NetworkContext(), modules={"speed": sp, "latency": lat}, started_at=when)
    r.run_id = rid
    return r


def test_period_of_uses_local_hours():
    assert period_of(_at(14)) == "day" and period_of(_at(21)) == "evening" and period_of(_at(3)) == "night"
    import pandas as pd
    assert period_of(pd.Timestamp(_at(21))) == "evening"


def test_min_p_makes_small_samples_explicit():
    assert min_p(3, 3) == pytest.approx(0.1)
    assert min_p(4, 3) == pytest.approx(2 / 35)
    assert min_p(5, 5) < 0.05


def test_insufficient_runs_give_insufficient_data():
    day = [_speed_run(_at(13 + i), 47.0, rid=i) for i in range(3)]
    eve = [_speed_run(_at(20 + i), 30.0, rid=10 + i) for i in range(2)]
    c = compare_periods(day, eve)
    assert not c.sufficient
    assert c.row("dl_apple").verdict == "insufficient data"


def test_three_vs_three_cannot_be_significant_but_is_reported_as_consistent():
    day = [_speed_run(_at(13 + i), 47.0 + i * 0.1, rid=i) for i in range(3)]
    eve = [_speed_run(_at(20 + i), 30.0 + i * 0.1, rid=10 + i) for i in range(3)]
    row = compare_periods(day, eve).row("dl_apple")
    assert row.p_value is not None and row.p_value >= 0.1 - 1e-9
    assert row.verdict == "consistent difference" and row.direction == "worse" and row.overlap is False


def test_small_differences_are_not_meaningful():
    day = [_speed_run(_at(13 + i), 47.0 + i * 0.2, rid=i) for i in range(3)]
    eve = [_speed_run(_at(20 + i), 46.8 + i * 0.2, rid=10 + i) for i in range(3)]
    assert compare_periods(day, eve).row("dl_apple").verdict == "no meaningful difference"


def test_significance_is_possible_with_enough_runs():
    day = [_speed_run(_at(9 + i), 47.0 + i * 0.1, rid=i) for i in range(6)]
    eve = [_speed_run(_at(19 + i % 5, 17), 30.0 + i * 0.1, rid=10 + i) for i in range(6)]
    row = compare_periods(day, eve).row("dl_apple")
    assert row.p_adjusted is not None and row.p_adjusted < 0.05 and row.verdict == "significant"


def test_split_runs_ignores_night_and_import_runs():
    imp = RunResult("x", "manual", NetworkContext(), modules={"wifi_privileged": ModuleResult("wifi_privileged")},
                    started_at=_at(14))
    day, eve = split_runs([_speed_run(_at(14), 47), _speed_run(_at(21), 46), _speed_run(_at(2), 45), imp])
    assert len(day) == 1 and len(eve) == 1


# --- optimisation plan ------------------------------------------------------------------------

def _wifi_runs(n: int, **speed_kw) -> list[RunResult]:
    out = []
    for i in range(n):
        r = make_run(wifi=wifi(rate=300), gateway=gateway(), speed=speed_nq(**speed_kw))
        r.context = replace(r.context, interface="en0", is_wifi=True)
        r.started_at = _at(13 + i)
        r.issues = analyze(r)
        out.append(r)
    return out


def test_plan_order_and_every_step_has_rollback_and_verification():
    keys = [s.key for s in STEPS]
    assert keys == ["plan_entry", "plan_compare", "ethernet", "time_of_day", "dns", "app_load", "sqm", "channel",
                    "isp_report"]
    for lang in ("fr", "en", "ar"):
        for s in STEPS:
            for fld in ("title", "hypothesis", "prereq", "steps", "rollback", "verify", "benefit"):
                assert t(f"opt.{s.key}.{fld}", lang).strip(), (lang, s.key, fld)


def test_plan_without_plan_speed_blocks_comparison_and_isp_report():
    plan = {s.spec.key: s for s in build_plan(_wifi_runs(3), Preferences())}
    assert plan["plan_entry"].status == "todo"
    assert plan["plan_compare"].status == "blocked" and plan["isp_report"].status == "blocked"
    assert plan["ethernet"].status == "todo"


def test_plan_met_means_no_isp_claim():
    plan = {s.spec.key: s for s in build_plan(_wifi_runs(3, dl=46.0), Preferences(plan_down_mbps=50))}
    assert plan["plan_compare"].status == "done" and plan["plan_compare"].status_key == "opt.st.plan_ok"
    assert plan["isp_report"].status == "not_needed"


def test_plan_below_contract_prepares_isp_report():
    plan = {s.spec.key: s for s in build_plan(_wifi_runs(3, dl=46.0), Preferences(plan_down_mbps=100))}
    assert plan["plan_compare"].status_key == "opt.st.plan_below"
    assert plan["isp_report"].status == "todo" and plan["isp_report"].evidence == "strong"


def test_hardware_steps_are_not_needed_without_confirmed_evidence():
    plan = {s.spec.key: s for s in build_plan(_wifi_runs(3), Preferences())}
    # ping-only loss under load: app-traffic check first, SQM (new hardware) not yet
    assert plan["app_load"].status == "todo"
    assert plan["sqm"].status == "not_needed"
    # no CCA and a good SNR: changing channel would be a guess
    assert plan["channel"].status == "not_needed"


def _cmp(verdict: str, change: float, min_change: float = 2.0) -> Comparison:
    return Comparison("Download", "Mbps", "higher", 3, 3, 47.0, 47.0 + change, change, None, 0.5, verdict,
                      min_change=min_change, module="speed", metric="download_mbps", p_adjusted=0.5)


def test_experiment_outcomes():
    assert outcome(None) == "insufficient data"
    assert outcome(_cmp("insufficient data", 0)) == "insufficient data"
    assert outcome(_cmp("improved", 5)) == "improved"
    assert outcome(_cmp("worse", -5)) == "degraded"
    assert outcome(_cmp("below practical threshold", 0.5)) == "no meaningful difference"
    assert outcome(_cmp("no significant change", 0.5)) == "no meaningful difference"
    # a large but non-significant change is not "no difference": more runs could settle it
    assert outcome(_cmp("no significant change", 6.0)) == "insufficient data"


# --- explanations -----------------------------------------------------------------------------

def test_every_topic_answers_the_14_questions_in_every_language():
    assert len(QUESTIONS) == 14
    for lang in ("fr", "en", "ar"):
        for topic in TOPICS:
            e = explain(topic, 10.0, runs=3, lang=lang, context={"download": 47.0})
            items = e.items(lang)
            assert len(items) == 14
            assert all(q.strip() and a.strip() for _, q, a in items), (lang, topic)


def test_download_cannot_be_judged_without_a_plan():
    assert explain("download", 46.7).rating == "unknown"
    e = explain("download", 46.7, prefs=Preferences(plan_down_mbps=50), lang="en")
    assert e.rating == "good" and "93 %" in e.meaning


def test_ratings_use_documented_thresholds():
    assert explain("rssi", -57.2).rating == "good"
    assert explain("rssi", -72).rating == "acceptable"
    assert explain("rssi", -80).rating == "concerning"
    assert explain("dns_uncached", 36.8).rating == "good"
    assert explain("dns_uncached", 120).rating == "acceptable"
    assert explain("dns_uncached", 200).rating == "concerning"
    assert explain("loss", 0.0).rating == "good"


def test_phy_is_rated_against_the_measured_internet_speed():
    e = explain("phy", 300, context={"download": 46.7}, lang="en")
    assert e.rating == "good" and "150" in e.meaning
    assert explain("phy", 300).rating == "unknown"  # nothing to compare with
    text = phy_vs_internet(300, 46.7, "en")
    assert "300" in text and "46.7" in text and "150" in text


def test_unavailable_values_have_no_rating_and_no_confidence():
    e = explain("channel_util", None, lang="en", reason="needs a manual import")
    assert e.rating == "unknown" and e.confidence == "none" and "needs a manual import" in e.meaning


def test_confidence_grows_with_repetition():
    assert explain("rtt_inet", 5, runs=1).confidence == "medium"
    assert explain("rtt_inet", 5, runs=4).confidence == "high"
    assert explain("loaded_latency", 50, status="estimated", runs=4).confidence == "low"


def test_thresholds_are_configurable(home, monkeypatch, tmp_path):
    from wifi_doctor.analysis.thresholds import overrides_path
    p = overrides_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"ex_inet_rtt_good": 3.0, "unknown_field": 1}')
    th = load_thresholds()
    assert th.ex_inet_rtt_good == 3.0 and th.ex_jitter_good == DEFAULT.ex_jitter_good
    assert explain("rtt_inet", 5.0, thresholds=th).rating != "good"


def test_glossary_is_complete_in_three_languages():
    for lang in ("fr", "en", "ar"):
        rows = glossary(lang)
        assert len(rows) >= 30 and all(term and d for _, term, d in rows)
