"""French / English / Arabic: every page renders in every language without English leftovers,
Arabic switches the layout to right-to-left, and PDFs render in all three languages."""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime, timezone

import pytest
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from tests.dashboard.conftest import MAC_RE, PAGES, all_text, page_test
from wifi_doctor.core.config import db_path
from wifi_doctor.core.prefs import load_prefs, save_prefs
from wifi_doctor.i18n import catalog, t
from wifi_doctor.reporting.analytics import ReportSpec, build_report_data
from wifi_doctor.reporting.pdf import render_pdf
from wifi_doctor.storage import Database

from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "wifi_doctor" / "dashboard" / "app.py"
ARABIC = re.compile(r"[\u0600-\u06FF]")
AT = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def _english_leftovers(text: str, lang: str) -> list[str]:
    """English catalogue sentences (long enough to be unambiguous) that appear verbatim in a page."""
    en, other = catalog("en"), catalog(lang)
    found = []
    for k, v in en.items():
        if len(v) < 30 or other.get(k) == v or "{" in v:
            continue
        if v in text:
            found.append(k)
    return found


@pytest.mark.parametrize("lang", ["fr", "ar"])
@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_without_english_leftovers(populated, page, lang):
    at = page_test(page, lang)
    assert not at.exception, at.exception
    text = all_text(at)
    assert _english_leftovers(text, lang) == []
    if lang == "ar":
        assert ARABIC.search(text), page
    assert not MAC_RE.search(text)


@pytest.mark.parametrize("lang,rtl", [("fr", False), ("en", False), ("ar", True)])
def test_language_preference_sets_layout_direction(populated, lang, rtl):
    save_prefs(lang=lang)
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception, at.exception
    css = "\n".join(m.value for m in at.markdown)
    assert ("direction: rtl" in css) is rtl
    assert t("page.overview", lang) in [x.value for x in at.title]
    # the selection survives a restart (new session reads the stored preference)
    at2 = AppTest.from_file(str(APP), default_timeout=30).run()
    assert at2.sidebar.selectbox[0].value == lang


def test_language_selector_persists_choice(populated):
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    at.sidebar.selectbox[0].select("ar").run()
    assert not at.exception, at.exception
    assert load_prefs().lang == "ar"


def _pdf_text(lang: str) -> tuple[int, str]:
    d = Database(db_path())
    try:
        spec = ReportSpec(run_ids=[1, 2, 3, 4, 5, 6], lang=lang)
        pdf = render_pdf(build_report_data(d, spec, generated_at=AT, prefs=load_prefs()), "WD-2026-0042")
    finally:
        d.close()
    reader = PdfReader(io.BytesIO(pdf))
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    return len(reader.pages), unicodedata.normalize("NFKC", text)


@pytest.mark.parametrize("lang", ["fr", "en", "ar"])
def test_pdf_renders_in_every_language(populated, lang):
    pages, text = _pdf_text(lang)
    assert pages >= 6
    assert not MAC_RE.search(text) and "Net2-5G" not in text
    assert "WD-2026-0042" in text
    if lang == "ar":
        assert len(ARABIC.findall(text)) > 2000
        # no English section heading leaks into the Arabic report
        for k in ("pdf.s1", "pdf.s3", "pdf.s5", "pdf.s7"):
            assert t(k, "en") not in text
        # numbers and technical identifiers stay readable left-to-right
        assert "Mbps" in text and "1.1.1.1" in text
    else:
        flat = " ".join(text.split())
        for k in ("pdf.s1", "pdf.s2", "pdf.s3", "pdf.s5", "pdf.s7"):
            assert t(k, lang) in flat, (k, lang)
        if lang == "fr":
            assert t("pdf.s1", "en") not in flat


def test_arabic_pdf_uses_embedded_unicode_fonts(populated):
    d = Database(db_path())
    try:
        pdf = render_pdf(build_report_data(d, ReportSpec(run_ids=[1, 2, 3], lang="ar"), generated_at=AT,
                                           prefs=load_prefs()), "WD-2026-0043")
    finally:
        d.close()
    reader = PdfReader(io.BytesIO(pdf))
    fonts = set()
    for p in reader.pages:
        res = p.get("/Resources") or {}
        for f in (res.get("/Font") or {}).values():
            fonts.add(str(f.get_object().get("/BaseFont")))
    assert any("DejaVu" in f for f in fonts), fonts
