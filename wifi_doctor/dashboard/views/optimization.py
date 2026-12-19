"""Guided optimisation: the ordered, evidence-driven plan (optimization.plan) and, for each
experiment, its hypothesis, risk, cost, rollback and verification. WiFi Doctor applies nothing."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ...core.prefs import load_prefs
from ...i18n import t
from ...optimization.catalogue import CATEGORIES, Entry, build_catalogue
from ...optimization.plan import PlanStep, build_plan
from .. import data, theme, ui

STATUS_KIND = {"todo": "info", "done": "good", "waiting": "warning", "blocked": "neutral", "not_needed": "neutral"}
STATUS_ICON = {"todo": "▶", "done": "✔", "waiting": "⏳", "blocked": "⛔", "not_needed": "—"}
SORTS = ("order", "benefit", "evidence", "risk", "cost", "difficulty")
RANK = {"benefit": {"high": 0, "medium": 1, "low": 2, "unknown": 3},
        "evidence": {"strong": 0, "moderate": 1, "weak": 2, "none": 3},
        "risk": {"none": 0, "low": 1, "medium": 2, "high": 3},
        "cost": {"none": 0, "low": 1, "medium": 2, "high": 3},
        "difficulty": {"easy": 0, "moderate": 1, "advanced": 2}}


def render() -> None:
    ui.header(t("page.optimization"), t("optp.subtitle"))
    runs = data.all_runs()
    if not runs:
        ui.empty_state(t("page.optimization"))
        return
    prefs, cca = load_prefs(), data.cca(runs)
    plan = build_plan(runs, prefs, cca=cca)
    st.info(t("optp.principles"), icon="🧭")
    tab_plan, tab_cat = st.tabs([t("optp.tab_plan"), t("optp.tab_catalogue")])
    with tab_plan:
        _plan(plan)
    with tab_cat:
        _catalogue(build_catalogue(runs, prefs, plan, cca))
    st.caption(t("optp.never_applies"))


VERDICT_KIND = {"act": "warning", "measure": "info", "ok": "good", "not_supported": "neutral", "no_source": "neutral"}
VERDICT_ICON = {"act": "▶", "measure": "◔", "ok": "✔", "not_supported": "—", "no_source": "○"}


def _catalogue(entries: list[Entry]) -> None:
    st.markdown(t("optp.cat_intro"))
    area = st.segmented_control(t("optp.cat_area"), ["all", *CATEGORIES], default="all", key="opt_area",
                                format_func=lambda k: t("optp.cat_all") if k == "all" else t(f"cat.area.{k}")) or "all"
    shown = [e for e in entries if area in ("all", e.lever.category)]
    ui.table(pd.DataFrame([{
        t("col.opportunity"): e.text("title"), t("optp.cat_area"): t(f"cat.area.{e.lever.category}"),
        t("col.verdict"): f"{VERDICT_ICON[e.verdict]} {t(f'cat.verdict.{e.verdict}')}",
        t("col.evidence_strength"): t(f"opt.evidence.{e.evidence}"), t("col.benefit_level"): t(f"level.{e.benefit}"),
        t("col.risk"): t(f"risk.{e.risk}"), t("col.cost"): t(f"cost.{e.cost}"),
        t("col.difficulty"): t(f"difficulty.{e.difficulty}"), t("col.who"): t(f"opt.actor.{e.actor}"),
        t("col.equipment"): t(f"equip.{e.lever.equipment}")} for e in shown]))
    for e in shown:
        color = theme.status_color(VERDICT_KIND[e.verdict])
        with st.expander(f"{VERDICT_ICON[e.verdict]} {e.text('title')} — {t(f'cat.verdict.{e.verdict}')}",
                         expanded=e.verdict == "act"):
            st.markdown(f'<span class="wd-tag" style="color:{color}">{t(f"cat.verdict.{e.verdict}")}</span> '
                        f'**{t("field.why")}** {e.why()}', unsafe_allow_html=True)
            for fld in ("hypothesis", "benefit", "prereq"):
                st.markdown(f"**{t(f'field.{fld}')}** {e.text(fld)}")
            st.markdown(f"**{t('field.equipment')}** {t(f'equip.{e.lever.equipment}')}")
            for fld in ("steps", "rollback", "verify"):
                st.markdown(f"**{t(f'field.{fld}')}** {e.text(fld)}")


def _plan(plan: list[PlanStep]) -> None:

    f1, f2 = st.columns([2, 3])
    sort = f1.selectbox(t("optp.sort"), SORTS, format_func=lambda k: t(f"optp.sort.{k}"), key="opt_sort")
    hide = f2.toggle(t("optp.hide_not_needed"), value=False, key="opt_hide")
    steps = [s for s in plan if not (hide and s.status == "not_needed")]
    if sort != "order":
        attr = {"benefit": lambda s: s.spec.benefit, "evidence": lambda s: s.evidence, "risk": lambda s: s.spec.risk,
                "cost": lambda s: s.spec.cost, "difficulty": lambda s: s.spec.difficulty}[sort]
        steps = sorted(steps, key=lambda s: (RANK[sort][attr(s)], s.order))

    ui.table(pd.DataFrame([{
        "#": s.order, t("col.step"): s.text("title"), t("col.status"): f"{STATUS_ICON[s.status]} "
                                                                       f"{t(f'opt.status.{s.status}')}",
        t("col.benefit_level"): t(f"level.{s.spec.benefit}"), t("col.evidence_strength"): t(f"opt.evidence.{s.evidence}"),
        t("col.risk"): t(f"risk.{s.spec.risk}"), t("col.cost"): t(f"cost.{s.spec.cost}"),
        t("col.difficulty"): t(f"difficulty.{s.spec.difficulty}"), t("col.who"): t(f"opt.actor.{s.spec.actor}"),
        t("col.reversible"): t("word.yes") if s.spec.reversible else t("word.no")} for s in steps]))
    st.caption(t("optp.table_caption"))

    for s in steps:
        color = theme.status_color(STATUS_KIND[s.status])
        with st.expander(f"{STATUS_ICON[s.status]} {s.order}. {s.text('title')} — {t(f'opt.status.{s.status}')}",
                         expanded=s.status in ("todo", "waiting") and s.order <= 4):
            st.markdown(f'<span class="wd-tag" style="color:{color}">{t(f"opt.status.{s.status}")}</span> '
                        f'{s.status_text()}', unsafe_allow_html=True)
            st.markdown(f"**{t('field.hypothesis')}** {s.text('hypothesis')}")
            st.markdown(f"**{t('field.benefit')}** {s.text('benefit')}")
            st.markdown(f"**{t('field.prereq')}** {s.text('prereq')}")
            st.markdown(f"**{t('field.steps')}** {s.text('steps')}")
            st.markdown(f"**{t('field.rollback')}** {s.text('rollback')}")
            st.markdown(f"**{t('field.verify')}** {s.text('verify')}")
            if s.key_link():
                st.caption(t("optp.where", page=t(f"page.{s.key_link()}")))
