"""Optimisation catalogue: coverage, evidence-based verdicts, ranking, complete texts."""

import string

import pytest

from tests.unit.test_v03_features import _wifi_runs
from wifi_doctor.analysis.cca import CcaState
from wifi_doctor.core.models import Confidence, Dimension, Issue, Severity, utcnow
from wifi_doctor.core.prefs import Preferences
from wifi_doctor.i18n import LANGS, catalog
from wifi_doctor.optimization.catalogue import (CATEGORIES, EVIDENCE, LEVELS, LEVERS, RISKS, TEXT_FIELDS, VERDICTS,
                                                build_catalogue)


def cat(runs, prefs=None, **kw):
    return {e.lever.key: e for e in build_catalogue(runs, prefs or Preferences(), **kw)}


def busy(*values):
    return CcaState("imported", tuple((i, utcnow(), float(v)) for i, v in enumerate(values)), len(values))


def test_covers_every_area_and_never_crashes_without_data():
    entries = build_catalogue([], Preferences())
    assert {e.lever.category for e in entries} == set(CATEGORIES) and len(entries) == len(LEVERS)
    assert not any(e.verdict in ("act", "ok") for e in entries)  # no data, no conclusion


@pytest.mark.parametrize("lang", LANGS)
def test_every_entry_is_complete_in_every_language(lang):
    for runs in ([], _wifi_runs(3)):
        for cca in (CcaState("not_imported"), CcaState("unsupported", (), 1), busy(20), busy(80, 85, 90)):
            for e in build_catalogue(runs, Preferences(), cca=cca):
                for text in [e.why(lang), *(e.text(f, lang) for f in TEXT_FIELDS)]:
                    assert text and not text.startswith(("cat.", "opt.")) and "{" not in text, (e.lever.key, text)


def test_texts_have_the_same_placeholders():
    def names(s):
        return {f for _, f, _, _ in string.Formatter().parse(s) if f}
    en = catalog("en")
    for lang in LANGS:
        assert all(names(catalog(lang)[k]) == names(v) for k, v in en.items() if k.startswith("cat."))


def test_ranking_is_a_plain_sort():
    entries = build_catalogue(_wifi_runs(3), Preferences(plan_down_mbps=100))
    keys = [(VERDICTS.index(e.verdict), EVIDENCE.index(e.evidence), LEVELS.index(e.benefit), RISKS.index(e.risk))
            for e in entries]
    assert keys == sorted(keys)


def test_no_risky_change_without_evidence():
    c = cat(_wifi_runs(3))
    assert c["channel"].verdict == c["sqm"].verdict == "not_supported" and c["width"].verdict == "measure"
    runs = _wifi_runs(3)
    runs[-1].module("wifi").add("channel_width_mhz", 80, "MHz")
    assert cat(runs)["width"].verdict == "not_supported"
    assert cat(runs, cca=busy(80, 85))["width"].verdict == "not_supported"  # only 2 captures
    assert cat(runs, cca=busy(80, 85, 90))["width"].verdict == "act"


def test_unmeasurable_items_give_no_figure():
    c = cat(_wifi_runs(3))
    for key in ("device_traffic", "device_band", "game_server"):
        assert c[key].verdict == "no_source" and not any(ch.isdigit() for ch in c[key].why("en"))


def test_link_rate_natural_experiment():
    """Link rate doubled while download did not follow: Wi-Fi is not the limit."""
    runs = _wifi_runs(4)
    for i, r in enumerate(runs):
        r.module("wifi").get("tx_rate_mbps").value = 650.0 if i == 3 else 300.0
    e = cat(runs)["link_rate"]
    assert e.verdict == "ok" and e.why_key == "cat.link_rate.st.varied" and "650" in e.why("en")


def test_one_atypical_run_does_not_close_a_step():
    """Loss under load seen in 3 of 4 runs stays to be checked although the latest run lacks it."""
    runs = _wifi_runs(4)

    def issue(code):
        return Issue(code, "t", Dimension.LATENCY_UNDER_LOAD, Severity.MEDIUM, [], "", Confidence.LOW, "", "")
    for r in runs[:-1]:
        r.issues = [issue("load.loss_dl")]
    runs[-1].issues = [issue("other.finding")]
    assert cat(runs)["app_load"].verdict == "measure"
    for r in runs[:-1]:
        r.issues = [issue("other.finding")]
    assert cat(runs)["app_load"].verdict == "not_supported"
