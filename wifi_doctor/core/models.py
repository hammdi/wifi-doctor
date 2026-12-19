"""Core data model.

Every value carries its provenance: whether it was MEASURED directly, ESTIMATED
(derived, inferred or from a source known to be imprecise), or UNAVAILABLE (with
a reason). Issues separate measured evidence from the hypothesis that explains it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import IntEnum, StrEnum
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Status(StrEnum):
    MEASURED = "measured"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"


@dataclass
class Measurement:
    metric: str
    value: float | str | None
    unit: str = ""
    status: Status = Status.MEASURED
    source: str = ""
    target: str = ""
    detail: str = ""
    samples: list[float] = field(default_factory=list)
    n: int | None = None  # number of observations behind `value`

    @property
    def numeric(self) -> float | None:
        return self.value if isinstance(self.value, (int, float)) and not isinstance(self.value, bool) else None

    @property
    def available(self) -> bool:
        return self.status != Status.UNAVAILABLE and self.value is not None


@dataclass
class ModuleResult:
    module: str
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None
    measurements: list[Measurement] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)  # data-quality notes
    errors: list[str] = field(default_factory=list)

    def add(self, metric: str, value: float | str | None, unit: str = "", *,
            status: Status = Status.MEASURED, source: str = "", target: str = "",
            detail: str = "", samples: list[float] | None = None,
            n: int | None = None) -> Measurement:
        m = Measurement(metric, value, unit, status, source, target, detail,
                        list(samples or []), n if n is not None else (len(samples) if samples else None))
        self.measurements.append(m)
        return m

    def unavailable(self, metric: str, reason: str, *, source: str = "", unit: str = "",
                    target: str = "") -> Measurement:
        return self.add(metric, None, unit, status=Status.UNAVAILABLE, source=source,
                        target=target, detail=reason)

    def get(self, metric: str, target: str | None = None) -> Measurement | None:
        for m in self.measurements:
            if m.metric == metric and (target is None or m.target == target):
                return m
        return None

    def value(self, metric: str, target: str | None = None) -> float | None:
        m = self.get(metric, target)
        return m.numeric if m is not None and m.available else None

    def targets(self, metric: str) -> list[str]:
        return [m.target for m in self.measurements if m.metric == metric]

    def finish(self) -> "ModuleResult":
        self.finished_at = utcnow()
        return self


class Severity(IntEnum):
    INFO = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Dimension(StrEnum):
    """Which aspect of the user's experience an issue limits."""
    THROUGHPUT = "throughput"
    LATENCY_UNDER_LOAD = "latency under load"
    LATENCY = "idle latency & stability"
    WIFI = "wi-fi link"
    DNS = "dns"
    LOCAL = "local network"
    MEASUREMENT = "measurement quality"


@dataclass
class Evidence:
    """A measured or estimated fact supporting an issue."""
    description: str
    module: str
    metric: str
    value: float | str | None
    unit: str = ""
    status: Status = Status.MEASURED
    target: str = ""

    @classmethod
    def of(cls, description: str, module: str, m: Measurement) -> "Evidence":
        return cls(description, module, m.metric, m.value, m.unit, m.status, m.target)


@dataclass
class Issue:
    code: str
    title: str
    dimension: Dimension
    severity: Severity
    evidence: list[Evidence]
    probable_cause: str  # a hypothesis, never presented as a fact
    confidence: Confidence
    recommendation: str
    expected_benefit: str  # qualitative; no invented percentages
    verify_with: str = ""  # how to confirm the effect with before/after measurements
    # Translation keys and parameters used to build the texts above, so the dashboard and the
    # PDF can show the same finding in any supported language (see wifi_doctor.i18n).
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = int(self.severity)
        return d


@dataclass
class NetworkContext:
    interface: str | None = None
    gateway: str | None = None
    local_ip: str | None = None
    subnet_mask: str | None = None
    cidr: str | None = None
    dns_servers: list[str] = field(default_factory=list)
    is_wifi: bool = False
    ssid: str | None = None  # sensitive: never logged, only stored locally
    os_version: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "NetworkContext":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class RunResult:
    label: str
    profile: str
    context: NetworkContext
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None
    modules: dict[str, ModuleResult] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    run_id: int | None = None

    def module(self, name: str) -> ModuleResult | None:
        return self.modules.get(name)
