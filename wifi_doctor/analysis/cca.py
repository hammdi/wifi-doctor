"""Channel utilisation (CCA): one place that says where the value stands and why.

macOS exposes CCA only in `sudo wdutil info` (the public CoreWLAN API has RSSI, noise,
channel and link rate, but no utilisation). The value is therefore *imported* from captures
the user makes, and every page, the plan, the assistant and the PDF read it through
``cca_state`` so they can never disagree.

States
    imported      at least one capture holds a valid CCA value
    unsupported   captures exist, but this macOS/hardware printed no CCA line
    invalid       captures exist, but the CCA value had a wrong unit or an impossible value
    not_imported  no capture yet
``measured`` would be a live reading by the app itself; no supported unprivileged source
exists, so that state is never produced. Overlapping networks in the cached scan are an
*estimate of interference* and never stand in for CCA.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from ..core import stats
from ..core.models import RunResult

# A capture describes the radio around the time it was taken: it is used for a set of runs only
# when it falls inside their period, with this margin on each side.
WINDOW = timedelta(days=7)
MIN_CAPTURES = 3  # fewer captures are anecdotal: they never justify a channel change


@dataclass(frozen=True)
class CcaState:
    state: str
    points: tuple[tuple[int, datetime, float], ...] = ()   # (import run id, imported at, %)
    captures: int = 0

    @property
    def available(self) -> bool:
        return bool(self.points)

    @property
    def values(self) -> list[float]:
        return [v for _, _, v in self.points]

    @property
    def median(self) -> float | None:
        return stats.median(self.values)

    @property
    def enough(self) -> bool:
        return len(self.points) >= MIN_CAPTURES

    @property
    def last_at(self) -> datetime | None:
        return self.points[-1][1] if self.points else None


NOT_IMPORTED = CcaState("not_imported")


def cca_state(imports: list[RunResult], runs: list[RunResult] | None = None) -> CcaState:
    """State of CCA for the given wdutil imports, limited to the period of ``runs`` when given."""
    if runs:
        lo = min(r.started_at for r in runs) - WINDOW
        hi = max(r.started_at for r in runs) + WINDOW
        imports = [i for i in imports if lo <= i.started_at <= hi]
    ms = [(i, i.modules["wifi_privileged"].get("cca_pct")) for i in sorted(imports, key=lambda r: r.started_at)
          if "wifi_privileged" in i.modules and not i.modules["wifi_privileged"].errors]
    if not ms:
        return NOT_IMPORTED
    points = tuple((i.run_id or 0, i.started_at, float(m.numeric)) for i, m in ms
                   if m is not None and m.available and m.numeric is not None)
    if points:
        return CcaState("imported", points, len(ms))
    last = ms[-1][1]
    detail = last.detail if last is not None else ""
    return CcaState("invalid" if "unexpected unit" in detail or "out of range" in detail else "unsupported", (), len(ms))
