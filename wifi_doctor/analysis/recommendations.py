"""From detected issues to actionable, reversible solutions.

The analysis rules say *what* is wrong and *why* (with a confidence). This catalogue adds
what the dashboard and the PDF need to present a solution responsibly: where the problem
sits (this Mac, Wi-Fi, router, ISP, external), who can act, prerequisites, the exact manual
steps, risk, cost, how to undo it and how to verify the effect. Texts live in the
translation catalogue under ``play.<code>.*``. WiFi Doctor never applies any of these changes.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.models import Confidence, Issue, Severity
from ..i18n import t
from .engine import ranked_bottlenecks
from .rules import RETIRED, render_field

LAYERS = ("mac", "wifi", "router", "isp", "external", "measurement")
RISKS = ("none", "low", "medium", "high", "unknown")
TEXT_FIELDS = ("who", "prereq", "steps", "rollback")


@dataclass(frozen=True)
class Playbook:
    layer: str          # one of LAYERS
    risk: str           # one of RISKS
    cost: str           # none | low | medium | high (money)
    difficulty: str     # easy | moderate | advanced
    reversible: bool
    actor: str          # you | isp | nobody


CATALOG: dict[str, Playbook] = {
    "wifi.weak_signal": Playbook("wifi", "low", "none", "easy", True, "you"),
    "wifi.unstable_signal": Playbook("wifi", "low", "none", "easy", True, "you"),
    "wifi.channel_overlap": Playbook("wifi", "medium", "none", "moderate", True, "you"),
    "wifi.band_24": Playbook("wifi", "low", "none", "easy", True, "you"),
    "wifi.link_limits_throughput": Playbook("wifi", "low", "none", "easy", True, "you"),
    "local.gateway_latency": Playbook("router", "low", "none", "easy", True, "you"),
    "local.gateway_loss": Playbook("router", "low", "none", "easy", True, "you"),
    "local.interface_errors": Playbook("mac", "low", "none", "easy", True, "you"),
    "measurement.background_traffic": Playbook("measurement", "none", "none", "easy", True, "you"),
    "measurement.throughput_variable": Playbook("measurement", "none", "none", "easy", True, "you"),
    "internet.packet_loss": Playbook("isp", "none", "none", "easy", True, "isp"),
    "internet.high_latency": Playbook("isp", "none", "none", "easy", True, "isp"),
    "internet.unstable": Playbook("isp", "none", "none", "easy", True, "isp"),
    "internet.path_latency": Playbook("external", "none", "none", "easy", True, "nobody"),
    "isp.throughput_ceiling": Playbook("isp", "none", "none", "easy", True, "you"),
    "isp.short_transfer_burst": Playbook("isp", "none", "none", "easy", True, "nobody"),
    "dns.slower_upstream": Playbook("isp", "low", "none", "easy", True, "you"),
    "dns.slow_recursion": Playbook("isp", "low", "none", "easy", True, "you"),
    "dns.failures": Playbook("router", "low", "none", "easy", True, "you"),
    "dns.proxy_overhead": Playbook("router", "low", "none", "easy", True, "you"),
    "load.bufferbloat": Playbook("router", "medium", "medium", "advanced", True, "you"),
    "load.inflow_latency": Playbook("external", "none", "none", "easy", True, "nobody"),
    "load.loss": Playbook("isp", "none", "none", "easy", True, "isp"),
}

_DEFAULT = Playbook("external", "unknown", "none", "moderate", True, "you")


def base_code(code: str) -> str:
    """load.loss_dl -> load.loss (direction-specific codes share one playbook)."""
    if code in CATALOG:
        return code
    return code.rsplit("_", 1)[0]


def playbook(code: str) -> Playbook:
    return CATALOG.get(base_code(code), _DEFAULT)


def play_text(code: str, field: str, lang: str | None = None) -> str:
    b = base_code(code)
    return t(f"play.{b}.{field}", lang) if b in CATALOG else t(f"play.default.{field}", lang)


def issue_text(issue: Issue, field: str, lang: str | None = None) -> str:
    """Localised text of an issue field; falls back to the stored English text for very old runs."""
    if issue.params.get("_keys"):
        return render_field(issue.params, field, lang)
    if issue.code in RETIRED:
        return t(f"retired.{issue.code}.{field}", lang)
    return {"title": issue.title, "cause": issue.probable_cause, "action": issue.recommendation,
            "benefit": issue.expected_benefit, "verify": issue.verify_with}.get(field, "")


@dataclass
class Solution:
    priority: int
    issue: Issue
    playbook: Playbook

    @property
    def layer(self) -> str:
        return self.playbook.layer

    @property
    def risk(self) -> str:
        return self.playbook.risk

    @property
    def actionable_locally(self) -> bool:
        return self.playbook.actor == "you"

    def text(self, field: str, lang: str | None = None) -> str:
        """who / prereq / steps / rollback from the playbook; benefit / verify / title / cause from the issue."""
        if field in TEXT_FIELDS:
            return play_text(self.issue.code, field, lang)
        if field == "impact":
            return t(f"impact.{self.issue.dimension}", lang)
        if field == "layer":
            return t(f"layer.{self.layer}", lang)
        return issue_text(self.issue, field, lang)


def solutions(issues: list[Issue]) -> list[Solution]:
    """Prioritised solutions for the ranked bottlenecks (INFO-only issues are left out)."""
    ranked = [i for i in ranked_bottlenecks(issues) if i.code not in RETIRED]
    return [Solution(n, i, playbook(i.code)) for n, i in enumerate(ranked, start=1)]


def review_note(code: str, lang: str | None = None) -> str:
    """A note for findings produced by retired rules (old stored runs not yet re-analysed)."""
    return t("review.retired_rule", lang) if code in RETIRED else ""


def is_confirmed(issue: Issue, consistency: float, runs: int) -> bool:
    """Confirmed = cause at least medium confidence, at least LOW severity, seen in ≥ 2/3 of at
    least 2 runs, and not produced by a retired rule. A single run can only produce suspected
    problems; low-confidence causes (e.g. ICMP-only loss) are always suspected."""
    return (runs >= 2 and consistency >= 2 / 3 and issue.confidence != Confidence.LOW
            and issue.severity >= Severity.LOW and issue.code not in RETIRED)
