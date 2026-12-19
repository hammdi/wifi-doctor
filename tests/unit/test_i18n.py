"""Translation system: completeness, placeholders, Arabic script, fallbacks and key usage."""

from __future__ import annotations

import re
import string

import pytest

from tests.i18n_keys import dynamic_patterns, static_keys
from wifi_doctor.i18n import DEFAULT_LANG, LANGS, Translator, catalog, is_rtl, normalize, set_lang, t

ARABIC = re.compile(r"[؀-ۿ]")
LATIN_WORD = re.compile(r"[A-Za-z]{4,}")
# technical tokens that legitimately stay in Latin script inside Arabic or French text
KEEP = {"Mbps", "kbps", "dBm", "Wi-Fi", "WiFi", "Doctor", "Ethernet", "Cloudflare", "Apple", "networkQuality",
        "sudo", "wdutil", "info", "import", "diagnose", "label", "baseline", "after", "Ollama", "Bonjour", "AirPlay",
        "MacBook", "GPON", "FTTH", "VDSL", "CAKE", "fq_codel", "codel", "Holm", "Mann", "Whitney", "Bonferroni",
        "CoreWLAN", "Location", "Services", "Terminal", "System", "Settings", "Network", "Details", "dig", "ping",
        "fping", "curl", "traceroute", "macOS", "qwen", "llama", "http", "https", "localhost", "example", "com",
        "ethernet", "wifi", "dns", "channel", "Huawei", "EchoLife", "true", "false"}


def _fields(s: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


@pytest.mark.parametrize("lang", [x for x in LANGS if x != "en"])
def test_same_keys_in_every_language(lang):
    en, other = catalog("en"), catalog(lang)
    assert sorted(set(en) - set(other)) == [], f"missing in {lang}"
    assert sorted(set(other) - set(en)) == [], f"extra in {lang}"


@pytest.mark.parametrize("lang", [x for x in LANGS if x != "en"])
def test_same_placeholders_in_every_language(lang):
    en, other = catalog("en"), catalog(lang)
    bad = [k for k in en if k in other and _fields(en[k]) != _fields(other[k])]
    assert bad == []


def test_every_key_used_in_the_code_exists():
    en = catalog("en")
    assert sorted(k for k in static_keys() if k not in en) == []


def test_every_dynamic_key_family_exists():
    en = catalog("en")
    # issue codes with a direction suffix (load.loss_ul) are codes, not translation keys
    pats = {p for p in dynamic_patterns() if not p.startswith("load.")}
    missing = [p for p in pats if not any(k.startswith(p.split("{")[0]) for k in en)]
    assert missing == []


def test_no_empty_values():
    for lang in LANGS:
        empty = [k for k, v in catalog(lang).items() if not str(v).strip()]
        assert empty == [], lang


def test_arabic_values_are_written_in_arabic():
    ar, en = catalog("ar"), catalog("en")
    # anything with at least one real word must contain Arabic script
    # placeholders ({value}) and acronyms (RSSI, ICMP) are not words to translate
    def words(s):
        return {w for w in LATIN_WORD.findall(re.sub(r"\{[^}]*\}", "", s)) if not w.isupper()} - KEEP
    untranslated = [k for k, v in ar.items() if words(en[k]) and not ARABIC.search(v)]
    assert untranslated == []


def test_french_is_not_a_copy_of_english():
    fr, en = catalog("fr"), catalog("en")
    long_same = [k for k, v in en.items() if len(v) > 25 and fr.get(k) == v]
    assert long_same == []


def test_fallbacks_and_unknown_languages():
    assert normalize("ar-EG") == "ar" and normalize("xx") == DEFAULT_LANG and normalize(None) == DEFAULT_LANG
    assert t("no.such.key", "fr") == "no.such.key"
    assert t("ex.confidence.medium", "en") .count("{runs}") == 1  # missing parameter never crashes
    assert is_rtl("ar") and not is_rtl("fr")
    set_lang("ar")
    try:
        assert t("nav.monitor") == catalog("ar")["nav.monitor"]
        assert Translator("en")("nav.monitor") == catalog("en")["nav.monitor"]
    finally:
        set_lang("en")


def test_default_language_is_french():
    from wifi_doctor.core.prefs import Preferences
    assert DEFAULT_LANG == "fr" and Preferences().lang == "fr"


def test_acronyms_are_kept():
    for lang in LANGS:
        c = catalog(lang)
        for key, acr in (("gl.rssi.term", "RSSI"), ("gl.snr.term", "SNR"), ("gl.sqm.term", "SQM"),
                         ("gl.dns.term", "DNS"), ("gl.icmp.term", "ICMP"), ("gl.tcp.term", "TCP")):
            assert acr in c[key], (lang, key)
