from __future__ import annotations

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ...i18n import t
from ...optimization.plan import outcome
from .. import data, theme, ui

VERDICTS = ("improved", "worse", "no significant change", "below practical threshold", "insufficient data")
VERDICT_KEY = {"improved": "verdict.improved", "worse": "verdict.worse", "no significant change": "verdict.no_sig",
               "below practical threshold": "verdict.below", "insufficient data": "verdict.insufficient"}
VERDICT_ICON = {"improved": "✅", "worse": "❌", "no significant change": "＝", "below practical threshold": "≈",
                "insufficient data": "❔"}


def verdict(v: str) -> str:
    return f"{VERDICT_ICON.get(v, '')} {t(VERDICT_KEY.get(v, 'verdict.insufficient'))}"


def spec_label(c) -> str:
    return t(f"spec.{c.module}.{c.metric}")


def _selector(col, title: str, runs: pd.DataFrame, default_label: str | None, key: str) -> tuple[list[int], str]:
    mode = col.radio(t("exp.select_by", group=title), ["label", "runs"], horizontal=True, key=f"{key}_mode",
                     format_func=lambda k: t(f"exp.by.{k}"))
    if mode == "label":
        labels = sorted(runs["label"].unique())
        idx = labels.index(default_label) if default_label in labels else 0
        lab = col.selectbox(t("exp.label_of", group=title), labels, index=idx, key=f"{key}_label")
        return runs[runs["label"] == lab]["run_id"].tolist(), lab
    lab = {r["run_id"]: data.run_label(r) for _, r in runs.iterrows()}
    ids = col.multiselect(t("exp.runs_of", group=title), list(lab), format_func=lambda i: lab[i], key=f"{key}_runs")
    return ids, ",".join(map(str, ids))


def comparison_table(comps) -> pd.DataFrame:
    return pd.DataFrame([{
        t("col.metric"): spec_label(c), t("hist.better_when"): t(f"better.{c.better}"),
        t("exp.col.base_median"): ui.fmt(c.baseline_median, c.unit), t("exp.col.base_n"): c.baseline_n,
        t("exp.col.after_median"): ui.fmt(c.after_median, c.unit), t("exp.col.after_n"): c.after_n,
        t("col.change"): ui.fmt(c.change, c.unit),
        t("exp.col.change_pct"): ui.fmt(c.change_pct, "%") if c.change_pct is not None else "—",
        t("exp.col.p"): ui.fmt(c.p_value), t("col.p_holm"): ui.fmt(c.p_adjusted),
        t("exp.col.min_change"): ui.fmt(c.min_change, c.unit), t("col.verdict"): verdict(c.verdict),
        t("exp.col.outcome"): t(f"verdict.{_outcome_key(outcome(c))}")} for c in comps])


def _outcome_key(o: str) -> str:
    return {"improved": "improved", "degraded": "degraded", "no meaningful difference": "no_difference",
            "insufficient data": "insufficient"}[o]


def render() -> None:
    ui.header(t("page.experiments"), t("exp.subtitle"))
    runs = data.runs_df()
    runs = runs[runs["modules"].apply(lambda m: m != ["wifi_privileged"])] if not runs.empty else runs
    if runs.empty:
        ui.empty_state(t("page.experiments"))
        return
    with st.expander(t("exp.how"), expanded=False):
        st.markdown(t("exp.verdict_help"))
        st.markdown(t("exp.workflow"))

    # Shareable links: ?baseline=1,2&after=3 (run ids) pre-select run groups once per session.
    for param, key in (("baseline", "exp_base"), ("after", "exp_after")):
        raw = st.query_params.get(param)
        if raw and f"{key}_runs" not in st.session_state:
            ids = [int(x) for x in raw.split(",") if x.strip().isdigit() and int(x) in set(runs["run_id"])]
            if ids:
                st.session_state[f"{key}_mode"] = "runs"
                st.session_state[f"{key}_runs"] = ids

    labels = sorted(runs["label"].unique())
    default_after = next((x for x in reversed(runs.sort_values("started")["label"].tolist()) if x != "baseline"), None)
    c1, c2 = st.columns(2)
    base_ids, base_name = _selector(c1, t("exp.baseline"), runs, "baseline", "exp_base")
    after_ids, after_name = _selector(c2, t("exp.after"), runs, default_after, "exp_after")
    if len(labels) < 2 and not st.session_state.get("exp_after_mode") == "runs":
        st.info(t("exp.one_label"), icon="ℹ️")
    if not base_ids or not after_ids:
        st.caption(t("exp.select_both"))
        return
    if set(base_ids) & set(after_ids):
        st.warning(t("exp.overlap"), icon="⚠️")
        return

    comps = data.compare(base_ids, after_ids)
    if not comps:
        st.info(t("exp.no_common"), icon="ℹ️")
        return
    st.subheader(t("exp.result", b=len(base_ids), a=len(after_ids)))
    counts = pd.Series([c.verdict for c in comps]).value_counts()
    cols = st.columns(5)
    for col, v in zip(cols, VERDICTS):
        col.metric(verdict(v), int(counts.get(v, 0)), border=True)
    ui.table(comparison_table(comps))
    if counts.get("insufficient data", 0):
        st.caption(t("exp.insufficient_note"))

    st.subheader(t("exp.distribution"))
    by_label = {spec_label(c): c for c in comps}
    label = st.selectbox(t("col.metric"), list(by_label), key="exp_metric")
    c = by_label[label]
    spec = next((s for s in data.DEFAULT_SPECS if s.module == c.module and s.metric == c.metric), None)
    if spec is not None:
        b, a = data.samples_for(base_ids, spec), data.samples_for(after_ids, spec)
        fig = go.Figure()
        for i, (name, vals) in enumerate(((t("exp.baseline"), b), (t("exp.after"), a))):
            fig.add_box(y=vals, name=name, marker_color=theme.series(i), boxpoints="all", jitter=0.35, pointpos=0,
                        hovertemplate="%{y:.2f} " + spec.unit + "<extra>" + name + "</extra>")
        theme.style(fig, y_title=spec.unit, height=320, legend=False)
        ui.chart(fig, pd.DataFrame({t("col.group"): [t("exp.baseline")] * len(b) + [t("exp.after")] * len(a),
                                    t("col.value"): b + a}), key="exp_box")

    st.subheader(t("exp.save"))
    with st.form("exp_save", clear_on_submit=True):
        name = st.text_input(t("exp.name"), max_chars=80)
        change = st.text_area(t("exp.change"), max_chars=500, height=80)
        if st.form_submit_button(t("common.save")):
            if not name.strip():
                st.error(t("exp.need_name"))
            else:
                eid = data.save_experiment(name.strip(), change.strip(), base_name, after_name, comps)
                st.success(t("exp.saved", id=eid))

    saved = data.experiments_df()
    st.subheader(t("exp.saved_title"))
    if saved.empty:
        st.caption(t("common.none_yet"))
    for _, e in saved.iterrows():
        with st.expander(f"#{e['id']} · {e['name']} · {e['created_at'][:16]}"):
            st.markdown(t("exp.saved_meta", change=e["change_description"] or "—", base=e["baseline_label"],
                          after=e["after_label"]))
            res = pd.DataFrame(json.loads(e["result_json"]))
            if not res.empty:
                show = pd.DataFrame({
                    t("col.metric"): [t(f"spec.{m}.{x}") if m else lbl for m, x, lbl in
                                      zip(res.get("module", [""] * len(res)), res.get("metric", [""] * len(res)),
                                          res["label"])],
                    t("exp.col.base_median"): res["baseline_median"], t("exp.col.after_median"): res["after_median"],
                    t("col.change"): res["change"], t("col.p_holm"): res.get("p_adjusted", res.get("p_value")),
                    t("col.verdict"): [verdict(v) for v in res["verdict"]]})
                ui.table(show)
