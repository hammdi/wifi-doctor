"""Directional isolates: added for the Arabic dashboard, removed before the PDF's own bidi layout."""

import pytest

from wifi_doctor.i18n import LRI, PDI, isolate, strip_isolates, t
from wifi_doctor.reporting.pdf import _Sanitizer
from wifi_doctor.reporting.rtl import visual


@pytest.mark.parametrize("text", [
    "Débit soutenu : 46,7 Mbps — l'« été »", "Sustained speed: 46.7 Mbps", "سرعة التنزيل المستدامة",
    "سرعة التنزيل 46.7 Mbps عبر 1.1.1.1", "192.168.100.1", "-57 dBm", "RSSI / SNR / PHY / CCA", ""])
def test_strip_keeps_every_visible_character(text):
    assert strip_isolates(text) == text
    assert strip_isolates(f"{LRI}{text}{PDI}") == text


def test_null_values():
    assert strip_isolates(None) == "" and isolate(None) is None and isolate("") == ""


def test_only_isolates_are_removed():
    kept = "\u200c\u200d\u200e\u200f"  # ZWNJ, ZWJ, LRM, RLM carry meaning in Arabic text
    assert strip_isolates(f"\u2066a{kept}b\u2067c\u2068d\u2069") == f"a{kept}bcd"


def test_isolate_wraps_values_but_not_arabic():
    assert isolate("-3.13 Mbps") == f"{LRI}-3.13 Mbps{PDI}" and isolate(1.5) == f"{LRI}1.5{PDI}"
    assert isolate(isolate("1.1.1.1")) == isolate("1.1.1.1")  # never nested
    assert isolate("الراوتر") == "الراوتر" and isolate(True) is True


def test_translation_isolates_only_in_arabic():
    for lang, expected in (("fr", False), ("en", False), ("ar", True)):
        assert (LRI in t("wifi.priv_ok", lang, id=7)) is expected


def test_pdf_paths_remove_isolates():
    clean = _Sanitizer([], "hidden")
    assert clean(f"{LRI}46.7 Mbps{PDI}") == "46.7 Mbps"
    shaped = visual(f"السرعة {LRI}46.7 Mbps{PDI} عبر {LRI}1.1.1.1{PDI}")
    assert "46.7 Mbps" in shaped and "1.1.1.1" in shaped and LRI not in shaped and PDI not in shaped
    assert visual("Latence 4.99 ms") == "Latence 4.99 ms"


class _Canvas:
    """Records what is drawn and where, to read a line back in visual (left to right) order."""

    def __init__(self):
        self.items = []

    def setFont(self, *a):
        pass

    def setFillColor(self, *a):
        pass

    def drawString(self, x, y, text):
        self.items.append((round(x, 3), text))


def _visual_line(markup):
    from wifi_doctor.reporting import pdf  # noqa: F401  (registers the fonts)
    from wifi_doctor.reporting.rtl import draw_line, words
    pdf_fonts = {"regular": "Helvetica", "bold": "Helvetica-Bold", "mono": "Courier"}
    c = _Canvas()
    draw_line(c, words(markup, pdf_fonts, 10), 500, 0, 3, None)
    return "|".join(t for _, t in sorted(c.items))


def test_arabic_paragraph_moves_edge_punctuation_to_the_reading_side():
    assert _visual_line("الخطوة 1).").startswith(".(|1|")           # drawn to the left of the number
    assert _visual_line("الوسم (baseline).").startswith(".(|baseline|)|")
    assert _visual_line("تغيير Mbps.").startswith(".|Mbps|")
    assert _visual_line("3. مقارنة").endswith("|.|3")
    assert _visual_line("الوصلة (PHY): 300 Mbps").startswith("300|Mbps|:(|PHY|)")


def test_arabic_paragraph_keeps_values_and_code_intact():
    assert "1.1.1.1" in _visual_line("أضف 1.1.1.1 الآن")
    assert "-55.5|dBm" in _visual_line("الإشارة -55.5 dBm الآن")
    assert "،|WiFi|Doctor" in _visual_line("في WiFi Doctor، وهي")
    assert _visual_line("8 (#1, #2)") == "8|(|#1|,|#2|)"
    assert "8|،|0|%" in _visual_line("الفشل 0 %، 8 قياسات")           # two values, not one
    assert _visual_line("ملاحظة DNS (#1, #2): يُبلغ").count(":|DNS|(|#1|,|#2|)|") == 1
    assert "40|←|80" in _visual_line("تضييق العرض 80 ← 40 الآن")        # from 80 to 40, read from the right
    assert "2.75|–|3.16|ms" in _visual_line("المدى 2.75 – 3.16 ms الآن")
    assert _visual_line("2026-12-16 13:55 → 2026-12-18 18:25") == "2026-12-16|13:55|→|2026-12-18|18:25"
    assert "46.7|Mbps" in _visual_line("السرعة 46.7 Mbps الآن")
    assert "Phase|2|,|read|only" in _visual_line("المصدر Phase 2, read only الآن")  # foreign sentence kept
    assert ".venv/bin/wifi-doctor" in _visual_line("شغّل `.venv/bin/wifi-doctor` الآن")
