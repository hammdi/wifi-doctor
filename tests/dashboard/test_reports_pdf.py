"""PDF analytical reports: generation, structure, missing data, privacy, reproducibility,
report history/regeneration, period comparison and the `wifi-doctor pdf` CLI."""

from __future__ import annotations

import io
import re
from datetime import date, datetime, timezone

import pytest
from pypdf import PdfReader

from tests.dashboard.conftest import MAC_RE, all_text, page_test
from wifi_doctor import cli
from wifi_doctor.analysis.recommendations import CATALOG, is_confirmed, playbook
from wifi_doctor.core.config import db_path
from wifi_doctor.core.prefs import load_prefs, save_prefs
from wifi_doctor.reporting import service
from wifi_doctor.reporting.analytics import NoData, ReportSpec, build_report_data
from wifi_doctor.reporting.pdf import render_pdf
from wifi_doctor.storage import Database

AT = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
SECTIONS = ["Executive summary", "Network environment", "Performance analysis", "Analytical charts",
            "Root cause analysis", "Recommendations", "Limitations and methodology",
            "Conclusion and roadmap"]


def _db() -> Database:
    return Database(db_path())


def _text(pdf: bytes) -> tuple[PdfReader, str]:
    reader = PdfReader(io.BytesIO(pdf))
    return reader, "\n".join(p.extract_text() or "" for p in reader.pages)


def _norm(s: str) -> str:
    return " ".join(s.split())


@pytest.fixture
def db(populated):
    d = _db()
    yield d
    d.close()


def _pdf(db, **spec) -> bytes:
    s = ReportSpec(**{"run_ids": [1, 2, 3, 4, 5, 6], "lang": "en", **spec})
    return render_pdf(build_report_data(db, s, generated_at=AT, prefs=load_prefs()), "WD-2026-0042")


def test_pdf_structure_sections_and_page_numbers(db):
    pdf = _pdf(db)
    assert pdf.startswith(b"%PDF")
    reader, text = _text(pdf)
    n = len(reader.pages)
    assert n >= 8
    flat = _norm(text)
    for i, title in enumerate(SECTIONS, start=1):
        assert f"{i:02d} {title}" in flat or title in flat, title
    assert f"Page 2 of {n}" in flat and f"Page {n} of {n}" in flat
    first = _norm(reader.pages[0].extract_text())
    assert "WD-2026-0042" in first and "WiFi Doctor" in first and "Analysis period" in first
    assert "measured" in flat and "unavailable" in flat  # provenance labels


def test_pdf_metadata_has_no_sensitive_information(db, populated):
    reader, _ = _text(_pdf(db))
    meta = {k: str(v) for k, v in (reader.metadata or {}).items()}
    blob = " ".join(meta.values())
    assert meta.get("/Author") == "WiFi Doctor"
    assert "Net2-5G" not in blob and str(populated) not in blob
    assert not MAC_RE.search(blob)
    import getpass
    assert getpass.getuser() not in blob


def test_pdf_privacy_ssid_hidden_by_default_and_no_macs(db):
    _, text = _text(_pdf(db))
    assert "Net2-5G" not in text
    assert not MAC_RE.search(text)
    _, shown = _text(_pdf(db, show_ssid=True))
    assert "Net2-5G" in shown


def test_pdf_is_reproducible_from_the_same_stored_data(db):
    assert _pdf(db) == _pdf(db)


def test_pdf_before_after_comparison_uses_holm(db):
    _, text = _text(_pdf(db, baseline_ids=[1, 2, 3], after_ids=[4, 5, 6]))
    flat = _norm(text)
    assert "Before / after comparison" in flat or "Before/after comparison" in flat
    assert "Holm" in flat
    assert "improved" in flat or "no significant change" in flat or "insufficient data" in flat


def test_pdf_with_missing_measurements(partial):
    d = _db()
    try:
        pdf = render_pdf(build_report_data(d, ReportSpec(run_ids=[1], lang="en"), generated_at=AT, prefs=load_prefs()),
                         "WD-2026-0001")
    finally:
        d.close()
    _, text = _text(pdf)
    flat = _norm(text)
    assert "unavailable" in flat
    assert "Executive summary" in flat and "Conclusion" in flat
    # nothing fabricated: a gateway-only run has no throughput figure anywhere
    assert not re.search(r"\d\s*Mbps", flat), re.search(r".{40}\d\s*Mbps", flat)


def test_empty_database_raises_nodata(home):
    d = _db()
    try:
        with pytest.raises(NoData):
            service.generate(d, ReportSpec(run_ids=[]))
        with pytest.raises(NoData):
            service.generate(d, ReportSpec(run_ids=[99]))
        assert d.list_reports() == []
    finally:
        d.close()


def test_user_provided_facts_are_labelled(db):
    save_prefs(router_model="Example Router X1", connection_type="Fibre (FTTH / GPON)", plan_down_mbps=50)
    _, text = _text(_pdf(db))
    flat = _norm(text)
    assert "Example Router X1" in flat and "user-provided" in flat


def test_generate_history_regenerate_and_numbering(db, populated):
    a = service.generate(db, ReportSpec(run_ids=[1, 2, 3], title="Week 1"), generated_at=AT)
    b = service.generate(db, ReportSpec(run_ids=[4, 5, 6], title="Week 2"), generated_at=AT)
    assert (a.report_no, b.report_no) == ("WD-2026-0001", "WD-2026-0002")
    assert a.path.exists() and b.path.exists() and a.path.parent == populated / "reports" / "pdf"
    original = a.path.read_bytes()
    c = service.regenerate(db, a.id, generated_at=AT)
    assert c.report_no == "WD-2026-0003" and a.path.read_bytes() == original  # previous report preserved
    rows = {r["report_no"]: r for r in db.list_reports()}
    assert rows["WD-2026-0003"]["regenerated_from"] == a.id
    assert rows["WD-2026-0001"]["pages"] == a.pages == service.page_count(original)
    # same stored data + same spec: identical content apart from the report number
    assert c.data.summary() == a.data.summary()
    with pytest.raises(KeyError):
        service.regenerate(db, 999)


def test_multiple_periods_select_runs_by_date(db):
    today = datetime.now().astimezone().date()
    assert len(service.runs_for_period(db, today, today)) == 7
    assert service.runs_for_period(db, date(2000, 1, 1), date(2000, 1, 2)) == []
    assert service.runs_for_period(db, None, None, ["after-test"]) == [4, 5, 6]


def test_report_summary_tracks_key_figures(db):
    s = service.generate(db, ReportSpec(run_ids=[1, 2, 3]), generated_at=AT).data.summary()
    assert s["runs"] == 3 and s["dl_apple"] == pytest.approx(47.0, abs=0.1)
    assert {"health", "period_start", "period_end", "confirmed", "suspected"} <= set(s)


def test_every_issue_has_a_playbook_with_rollback():
    from wifi_doctor.analysis.recommendations import play_text
    for code, pb in CATALOG.items():
        assert pb.risk in ("none", "low", "medium", "high", "unknown"), code
        for lang in ("fr", "en", "ar"):
            for field in ("who", "prereq", "steps", "rollback"):
                assert play_text(code, field, lang).strip(), (code, field, lang)
    assert playbook("load.bufferbloat_dl") is playbook("load.bufferbloat")


def test_under_review_finding_is_never_confirmed(populated):
    from wifi_doctor.core.models import Confidence, Dimension, Issue, Severity
    i = Issue("isp.path_dependent_throughput", "t", Dimension.THROUGHPUT, Severity.MEDIUM, [], "c",
              Confidence.HIGH, "r", "b")
    assert not is_confirmed(i, consistency=1.0, runs=4)
    j = Issue("dns.slower_upstream", "t", Dimension.DNS, Severity.MEDIUM, [], "c", Confidence.MEDIUM, "r", "b")
    assert is_confirmed(j, consistency=1.0, runs=4)
    assert not is_confirmed(j, consistency=0.25, runs=4)
    assert not is_confirmed(j, consistency=1.0, runs=1)


# --- CLI ------------------------------------------------------------------------------------

def test_cli_pdf_generate_list_regenerate(populated, capsys):
    assert cli.main(["pdf", "--runs", "baseline", "--title", "CLI report"]) == 0
    out = capsys.readouterr().out
    assert "WD-" in out and ".pdf" in out
    assert cli.main(["pdf", "--baseline", "baseline", "--after", "after-test"]) == 0
    assert cli.main(["pdf", "--regenerate", "1"]) == 0
    capsys.readouterr()
    assert cli.main(["pdf", "--list"]) == 0
    listing = capsys.readouterr().out
    assert listing.count("WD-") == 3 and "regenerated from #1" in listing
    assert len(list((populated / "reports" / "pdf").glob("*.pdf"))) == 3


def test_cli_pdf_errors(populated, capsys):
    assert cli.main(["pdf", "--from", "2000-01-01", "--to", "2000-01-02"]) == 1
    assert cli.main(["pdf", "--from", "yesterday"]) == 2
    assert cli.main(["pdf", "--baseline", "baseline"]) == 2
    assert cli.main(["pdf", "--regenerate", "42"]) == 1
    assert "Nothing to report" in capsys.readouterr().err


def test_cli_existing_commands_still_work(populated, capsys):
    assert cli.main(["history"]) == 0
    assert cli.main(["compare", "--baseline", "baseline", "--after", "after-test"]) == 0
    assert cli.main(["report", "1"]) == 0
    assert "p adj" in capsys.readouterr().out


# --- Reports page -----------------------------------------------------------------------------

def test_reports_page_empty_database(home):
    at = page_test("reports")
    assert not at.exception
    assert "No stored measurements" in all_text(at)


def test_reports_page_generates_and_lists_reports(populated):
    at = page_test("reports")
    assert not at.exception
    at.button(key="rep_go").click().run()
    assert not at.exception, at.exception
    text = all_text(at)
    assert "Report **WD-" in "\n".join(s.value for s in at.success) or "saved" in text
    assert len(list((populated / "reports" / "pdf").glob("WD-*.pdf"))) == 1
    at = page_test("reports")
    hist = [df.value for df in at.dataframe if "report_no" in df.value.columns]
    assert hist and len(hist[0]) == 1
    at.button(key="rep_regen").click().run()
    assert not at.exception
    assert len(list((populated / "reports" / "pdf").glob("WD-*.pdf"))) == 2


def test_reports_page_compare_periods(populated):
    at = page_test("reports")
    at.multiselect(key="rep_pa_ids").set_value([1, 2, 3]).run()
    at.multiselect(key="rep_pb_ids").set_value([4, 5, 6]).run()
    assert not at.exception, at.exception
    text = all_text(at)
    assert "no significant change" in text or "insufficient data" in text
    tables = [df.value for df in at.dataframe if "p (Holm)" in df.value.columns]
    assert tables and len(tables[0]) > 5


def test_settings_page_saves_user_provided_facts(populated):
    from wifi_doctor.core.prefs import load_prefs
    at = page_test("settings")
    assert not at.exception
    router = next(t for t in at.text_input if t.label == "Router model")
    router.set_value("My router")
    next(b for b in at.button if b.label == "Save").click().run()
    assert not at.exception
    assert load_prefs().router_model == "My router"
    assert not any("password" in (t.label or "").lower() for t in at.text_input)  # never a credential field
