"""Overall network health, derived only from classified issues (no new measurements)."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.models import Confidence, Issue, RunResult, Severity, Status
from .engine import ranked_bottlenecks

LEVELS = ("good", "good_unconfirmed", "fair", "poor", "unknown")


@dataclass
class Health:
    level: str
    title: str
    explanation: str
    drivers: list[Issue] = field(default_factory=list)

    def text(self, part: str, lang: str | None = None) -> str:
        """Localised ``title`` or ``text`` (keys ``health.<level>.title|text``)."""
        from ..i18n import t
        return t(f"health.{self.level}.{part}", lang)


def _has_measurements(run: RunResult) -> bool:
    return any(m.status != Status.UNAVAILABLE and m.metric != "module_status"
               for mod in run.modules.values() for m in mod.measurements)


def overall_health(run: RunResult | None) -> Health:
    """Poor: a HIGH/CRITICAL issue whose cause is at least medium-confidence.
    Fair: a MEDIUM issue with medium+ confidence, or a HIGH issue with low confidence.
    Good, with unconfirmed findings: only MEDIUM issues whose cause is low-confidence.
    Good: nothing above LOW."""
    if run is None or not _has_measurements(run):
        return Health("unknown", "No measurements yet", "Run a diagnostic to assess the network.")
    ranked = ranked_bottlenecks(run.issues)
    confident = [i for i in ranked if i.confidence != Confidence.LOW]
    poor = [i for i in confident if i.severity >= Severity.HIGH]
    if poor:
        return Health("poor", "Poor", "Significant problems are supported by the measurements.", poor)
    fair = [i for i in confident if i.severity == Severity.MEDIUM] + \
        [i for i in ranked if i.severity >= Severity.HIGH and i.confidence == Confidence.LOW]
    if fair:
        return Health("fair", "Fair", "Moderate problems were detected.", fair)
    unconfirmed = [i for i in ranked if i.severity == Severity.MEDIUM]
    if unconfirmed:
        return Health("good_unconfirmed", "Good — some findings need confirmation",
                      "No high-severity problem is supported by confident evidence. Some medium-severity "
                      "findings rest on low-confidence evidence and need follow-up before acting.", unconfirmed)
    return Health("good", "Good", "No medium- or high-severity problem detected by the measurements.",
                  [i for i in ranked if i.severity >= Severity.LOW])
