"""Discover the active network context (read-only)."""

from __future__ import annotations

import json

from ..collectors.netinfo import cidr_from, parse_route_get, parse_scutil_dns
from ..collectors.system_profiler import parse_system_profiler
from ..core.models import NetworkContext
from ..core.privacy import register_secret
from ..core.runner import Runner


def discover_context(runner: Runner) -> NetworkContext:
    ctx = NetworkContext()
    r = runner.run(["route", "-n", "get", "default"], timeout=5)
    if r.ok:
        info = parse_route_get(r.stdout)
        ctx.gateway, ctx.interface = info.get("gateway"), info.get("interface")
    else:
        ctx.notes.append("no default route: Internet tests will be unavailable")
    if ctx.interface:
        ip = runner.run(["ipconfig", "getifaddr", ctx.interface], timeout=5)
        mask = runner.run(["ipconfig", "getoption", ctx.interface, "subnet_mask"], timeout=5)
        ctx.local_ip = ip.stdout.strip() or None if ip.ok else None
        ctx.subnet_mask = mask.stdout.strip() or None if mask.ok else None
        if ctx.local_ip and ctx.subnet_mask:
            ctx.cidr = cidr_from(ctx.local_ip, ctx.subnet_mask)
    dns = runner.run(["scutil", "--dns"], timeout=5)
    if dns.ok:
        ctx.dns_servers = parse_scutil_dns(dns.stdout)
    ver = runner.run(["sw_vers", "-productVersion"], timeout=5)
    if ver.ok:
        ctx.os_version = ver.stdout.strip()
    sp = runner.run(["system_profiler", "SPAirPortDataType", "-json"], timeout=30)
    if sp.ok:
        snap = parse_system_profiler(sp.stdout, ctx.interface)
        if snap.error is None and snap.interface == ctx.interface and snap.connected:
            ctx.is_wifi = True
            ctx.ssid = snap.ssid
            register_secret(snap.ssid)
    return ctx


def context_summary(ctx: NetworkContext) -> str:
    d = ctx.to_dict()
    d["ssid"] = "<set>" if ctx.ssid else None
    return json.dumps(d, indent=2)
