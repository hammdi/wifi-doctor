"""Internet latency, jitter and packet loss (repeated ICMP samples, concurrent targets)."""

from __future__ import annotations

from ..collectors.ping import parse_ping, ping_command
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext
from ..core.runner import Runner
from .base import add_ping_measurements, unavailable_module


class LatencyDiagnostic:
    name = "latency"
    description = "Latency, jitter and packet loss to several Internet anycast targets"

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        if not ctx.gateway:
            return unavailable_module(self.name, "no default route")
        res = ModuleResult(self.name)
        targets = list(profile.internet_targets)
        timeout = profile.ping_count * profile.ping_interval_s + 15
        cmds = [ping_command(t, profile.ping_count, profile.ping_interval_s) for t in targets]
        for t, r in zip(targets, runner.run_parallel(cmds, timeout=timeout)):
            if r.error:
                res.unavailable("rtt_median_ms", f"ping failed: {r.error}", source="ping", target=t, unit="ms")
                res.errors.append(f"{t}: {r.error}")
                continue
            add_ping_measurements(res, parse_ping(r.stdout, t), t, "ping (ICMP)")
        res.facts["targets"] = targets
        res.notes.append("ICMP may be rate-limited or deprioritised by some hosts; loss is only treated as "
                         "real when it appears on more than one target.")
        return res.finish()
