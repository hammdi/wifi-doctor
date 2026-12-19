from __future__ import annotations

import logging

from ..core.models import Confidence, Dimension, Issue, RunResult, Severity
from .rules import ALL_RULES, Rule, View
from .thresholds import Thresholds, load_thresholds

log = logging.getLogger(__name__)

_CONF_ORDER = {Confidence.HIGH: 2, Confidence.MEDIUM: 1, Confidence.LOW: 0}


def analyze(run: RunResult, thresholds: Thresholds | None = None, rules: list[Rule] | None = None) -> list[Issue]:
    thresholds = thresholds or load_thresholds()
    view = View(run)
    issues: list[Issue] = []
    for rule in rules or ALL_RULES:
        try:
            issues.extend(rule(view, thresholds))
        except Exception:  # a broken rule must not hide the others
            log.exception("rule %s failed", rule.__name__)
    return sorted(issues, key=lambda i: (-int(i.severity), -_CONF_ORDER[i.confidence], i.code))


def bottlenecks(issues: list[Issue]) -> dict[Dimension, Issue | None]:
    """Most significant issue per dimension (None = nothing detected)."""
    out: dict[Dimension, Issue | None] = {d: None for d in Dimension if d != Dimension.MEASUREMENT}
    for i in issues:
        if i.dimension in out and out[i.dimension] is None:
            out[i.dimension] = i
    return out


_DIM_PRIORITY = [Dimension.THROUGHPUT, Dimension.LATENCY_UNDER_LOAD, Dimension.LATENCY, Dimension.WIFI,
                 Dimension.DNS, Dimension.LOCAL, Dimension.MEASUREMENT]


def ranked_bottlenecks(issues: list[Issue]) -> list[Issue]:
    """Issues that constrain the experience, ranked by severity *and* confidence in the cause
    ("most likely" bottleneck), then by how directly the dimension affects users."""
    cand = [i for i in issues if i.dimension != Dimension.MEASUREMENT and
            (i.severity >= Severity.LOW or i.dimension == Dimension.THROUGHPUT)]
    return sorted(cand, key=lambda i: (-(int(i.severity) + _CONF_ORDER[i.confidence]),
                                       _DIM_PRIORITY.index(i.dimension), i.code))
