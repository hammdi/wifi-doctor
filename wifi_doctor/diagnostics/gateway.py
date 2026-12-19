"""Gateway (router) response time: isolates the local Wi-Fi + router segment."""

from __future__ import annotations

from ..collectors.ping import parse_ping, ping_command
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext
from ..core.runner import Runner
from .base import add_ping_measurements, unavailable_module


class GatewayDiagnostic:
    name = "gateway"
    description = "Round-trip time, jitter and loss to the default gateway"

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        if not ctx.gateway:
            return unavailable_module(self.name, "no default gateway")
        res = ModuleResult(self.name)
        n = profile.gateway_ping_count
        r = runner.run(ping_command(ctx.gateway, n, profile.ping_interval_s),
                       timeout=n * profile.ping_interval_s + 15)
        if r.error:
            res.unavailable("rtt_median_ms", f"ping failed: {r.error}", source="ping", target="gateway", unit="ms")
            return res.finish()
        add_ping_measurements(res, parse_ping(r.stdout, ctx.gateway), "gateway", "ping (ICMP)")
        res.facts["gateway"] = ctx.gateway
        res.notes.append("Routers answer pings from their CPU at low priority; occasional slow replies "
                         "can be control-plane artefacts rather than forwarding delay.")
        return res.finish()
