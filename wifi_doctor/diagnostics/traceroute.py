"""Path analysis: where along the route latency is added."""

from __future__ import annotations

from ..collectors.traceroute import parse_traceroute, persistent_increases, traceroute_command
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext, Status
from ..core.runner import Runner
from .base import unavailable_module


class TracerouteDiagnostic:
    name = "traceroute"
    description = "Hop-by-hop path and persistent latency increases"

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        if not ctx.gateway:
            return unavailable_module(self.name, "no default route")
        res = ModuleResult(self.name)
        cmds = [traceroute_command(t, profile.traceroute_max_hops) for t in profile.traceroute_targets]
        paths = {}
        for target, r in zip(profile.traceroute_targets,
                             runner.run_parallel(cmds, timeout=profile.traceroute_max_hops * 3 * 2 + 10)):
            if r.error:
                res.unavailable("hop_count", f"traceroute failed: {r.error}", source="traceroute", target=target)
                continue
            hops = parse_traceroute(r.stdout)
            if not hops:
                res.unavailable("hop_count", "no hops parsed", source="traceroute", target=target)
                continue
            reached = target in hops[-1].ips
            res.add("hop_count", len(hops), "hops", source="traceroute", target=target,
                    detail="destination reached" if reached else "destination NOT reached")
            if reached and hops[-1].rtts:
                res.add("dest_rtt_median_ms", hops[-1].median_ms, "ms", source="traceroute", target=target,
                        samples=hops[-1].rtts)
            if len(hops) >= 2 and hops[1].rtts:
                res.add("isp_first_hop_rtt_ms", hops[1].median_ms, "ms", source="traceroute", target=target,
                        samples=hops[1].rtts, detail="hop 2: first router beyond your gateway")
            inc = persistent_increases(hops)
            if inc:
                hop_no, added = max(inc, key=lambda x: x[1])
                res.add("largest_persistent_increase_ms", added, "ms", status=Status.ESTIMATED,
                        source="traceroute (derived)", target=target,
                        detail=f"at hop {hop_no}; latency that persists to all later hops")
            private_beyond = [h.number for h in hops[1:] if h.private]
            silent = [h.number for h in hops if h.probes and h.lost == len(h.probes)]
            paths[target] = {
                "reached": reached,
                "hops": [{"hop": h.number, "ips": h.ips, "median_ms": h.median_ms, "lost": h.lost,
                          "probes": len(h.probes), "private": h.private} for h in hops],
                "persistent_increase": inc,
                "private_hops_beyond_gateway": private_beyond,
                "silent_hops": silent,
            }
        res.facts["paths"] = paths
        if any(p["silent_hops"] for p in paths.values()):
            res.notes.append("Hops showing '* * *' do not answer traceroute probes; this is normal and not loss.")
        return res.finish()
