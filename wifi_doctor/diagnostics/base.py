from __future__ import annotations

import logging
from typing import Protocol

from ..collectors.ping import PingResult
from ..core import stats
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext, Status
from ..core.runner import Runner

log = logging.getLogger(__name__)


class Diagnostic(Protocol):
    name: str
    description: str

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult: ...


def add_ping_measurements(res: ModuleResult, p: PingResult, target: str, source: str,
                          prefix: str = "") -> None:
    """Standard repeated-sample latency metrics for one ping series."""
    pre = f"{prefix}_" if prefix else ""
    if p.sent == 0:
        for metric in ("rtt_median_ms", "loss_pct"):
            res.unavailable(pre + metric, "ping produced no samples", source=source, target=target)
        return
    rtts = p.rtts
    if rtts:
        res.add(pre + "rtt_median_ms", stats.median(rtts), "ms", source=source, target=target, samples=rtts)
        res.add(pre + "rtt_min_ms", min(rtts), "ms", source=source, target=target, n=len(rtts))
        res.add(pre + "rtt_p95_ms", stats.percentile(rtts, 95), "ms", source=source, target=target, n=len(rtts))
        res.add(pre + "rtt_max_ms", max(rtts), "ms", source=source, target=target, n=len(rtts))
        if len(rtts) >= 2:
            res.add(pre + "rtt_stdev_ms", stats.stdev(rtts), "ms", source=source, target=target, n=len(rtts))
            res.add(pre + "jitter_ms", stats.jitter(rtts), "ms", source=source, target=target, n=len(rtts),
                    detail="mean |RTT(i) - RTT(i-1)|")
            res.add(pre + "spike_pct", stats.spike_pct(rtts), "%", source=source, target=target, n=len(rtts),
                    detail="samples > max(2x median, median + 10 ms)")
    else:
        res.unavailable(pre + "rtt_median_ms", "no replies received", source=source, target=target, unit="ms")
    res.add(pre + "loss_pct", p.loss_pct, "%", source=source, target=target, n=p.sent,
            detail=f"{p.sent - p.received} of {p.sent} lost")
    if not p.has_summary:
        res.notes.append(f"{target}: ping summary missing; loss computed from sequence numbers")


def unavailable_module(name: str, reason: str) -> ModuleResult:
    r = ModuleResult(name)
    r.errors.append(reason)
    r.add("module_status", None, status=Status.UNAVAILABLE, detail=reason)
    return r.finish()
