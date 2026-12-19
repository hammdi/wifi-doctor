"""WiFi Doctor Assistant: explains the network from stored measurements.

Two backends share the same grounding (``facts.FactSheet``):

- ``deterministic`` (always available): intent detection + templates, every statement cites a fact;
- ``ollama`` (optional): a local model rewrites the answer in natural language from the fact sheet
  and the deterministic draft, under strict rules (cite facts, separate facts / hypotheses /
  unknowns, never invent a plan, ISP setting, router capability or measurement, never present
  ICMP-only loss as confirmed). If the model is unavailable, slow or cites nothing, the
  deterministic answer is used or shown alongside a warning.

The assistant has no tools: it cannot run commands, change settings or contact the router.
"""

from __future__ import annotations

import re

from ..i18n import t
from . import ollama
from .deterministic import CITATION, Answer, answer as deterministic_answer, detect_intent
from .facts import FactSheet, build_facts

__all__ = ["Answer", "FactSheet", "build_facts", "ask", "detect_intent", "system_prompt", "ollama"]

_THINK = re.compile(r"<think>.*?</think>", re.S)


_FIGURE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:Mbps|Mbit/s|Mb/s|Gbps|ms|dBm|dB|MHz|GHz|%)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_PLAN_CLAIM = re.compile(r"(?:abonnement|forfait|contrat|\bplan\b|subscri|اشتراك)[^.!?\n]{0,60}?\d+(?:[.,]\d+)?\s*(?:Mbps|Mbit|Mb/s|Gbps)",
                         re.I)


def ungrounded_figures(text: str, sources: str) -> list[str]:
    """Figures with a unit in ``text`` that no number in ``sources`` explains (rounding allowed)."""
    known = [float(n.replace(",", ".")) for n in _NUMBER.findall(sources)]
    out = []
    for m in _FIGURE.finditer(text):
        raw = m.group(1).replace(",", ".")
        digits = len(raw.split(".")[1]) if "." in raw else 0
        if not any(round(k, digits) == float(raw) or abs(k - float(raw)) < 10 ** -digits / 2 + 1e-9 for k in known):
            out.append(m.group(0))
    return list(dict.fromkeys(out))


def system_prompt(lang: str) -> str:
    return t("as.llm.system", lang, language=t("lang.name", lang))


def _messages(question: str, sheet: FactSheet, draft: Answer, history: list[dict] | None) -> list[dict]:
    lang = sheet.lang
    context = t("as.llm.context", lang, facts=sheet.text(), draft=draft.markdown(lang))
    msgs = [{"role": "system", "content": system_prompt(lang)}, {"role": "system", "content": context}]
    for h in (history or [])[-4:]:
        if h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str):
            msgs.append({"role": h["role"], "content": h["content"][:2000]})
    msgs.append({"role": "user", "content": question[:2000]})
    return msgs


def ask(question: str, sheet: FactSheet, *, backend: str = "auto", model: str = "",
        history: list[dict] | None = None, timeout: float = 180.0) -> Answer:
    """Answer ``question`` from ``sheet``. ``backend``: auto | deterministic | ollama."""
    draft = deterministic_answer(question, sheet)
    if backend == "deterministic":
        return draft
    st = ollama.status()
    chosen = ollama.pick_model(st.models, model) if st.available else None
    if chosen is None:
        if backend == "ollama":
            draft.warning = t("as.llm.unavailable", sheet.lang)
        return draft
    try:
        text = _THINK.sub("", ollama.chat(chosen, _messages(question, sheet, draft, history), timeout=timeout)).strip()
    except Exception as e:  # network error, timeout, model error: fall back, never crash
        draft.warning = t("as.llm.failed", sheet.lang, error=type(e).__name__)
        return draft
    if not text:
        draft.warning = t("as.llm.failed", sheet.lang, error="empty")
        return draft
    known = {f.id for f in sheet.facts}
    cited = [c for c in dict.fromkeys(CITATION.findall(text)) if c in known]
    invented = [c for c in dict.fromkeys(CITATION.findall(text)) if c not in known]
    out = Answer(draft.intent, draft.sections, cited, backend=f"ollama:{chosen}", text=text)
    warnings = []
    if not cited:
        warnings.append(t("as.llm.no_citation", sheet.lang))
    elif invented:
        warnings.append(t("as.llm.bad_citation", sheet.lang, ids=", ".join(invented)))
    loose = ungrounded_figures(text, " ".join((sheet.text(), draft.markdown(sheet.lang), question)))
    if loose:
        warnings.append(t("as.llm.ungrounded", sheet.lang, figures=", ".join(loose)))
    plan = sheet.by_key("plan_down_mbps")
    if (plan is None or plan.number is None) and _PLAN_CLAIM.search(text):
        warnings.append(t("as.llm.plan_claim", sheet.lang))
    out.warning = " ".join(warnings) or out.warning
    return out
