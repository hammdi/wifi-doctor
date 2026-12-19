"""Local device discovery without extra dependencies (no nmap).

Sources: ICMP sweep with the system `fping`, the kernel ARP cache, and Bonjour
service browsing (`dns-sd -B`). MAC addresses are stored only as salted hashes.
"""

from __future__ import annotations

import ipaddress

from ..collectors.netinfo import parse_arp, parse_dnssd_service_types, parse_fping_alive
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext, Status
from ..core.privacy import hash_identifier, is_locally_administered
from ..core.runner import Runner
from .base import unavailable_module


class DevicesDiagnostic:
    name = "devices"
    description = "Devices on the local subnet (ICMP sweep + ARP cache + Bonjour)"

    def __init__(self, salt: bytes):
        self._salt = salt

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        if not ctx.cidr or not ctx.interface:
            return unavailable_module(self.name, "local subnet unknown")
        res = ModuleResult(self.name)
        net = ipaddress.ip_network(ctx.cidr)
        alive: list[str] = []
        if net.num_addresses - 2 <= profile.devices_max_hosts:
            r = runner.run(["fping", "-a", "-q", "-r", "1", "-t", "300", "-i", "5", "-g", ctx.cidr], timeout=90)
            # fping exits 1 when some hosts are unreachable: expected
            if r.error is None and r.returncode in (0, 1):
                alive = [ip for ip in parse_fping_alive(r.stdout) if ipaddress.ip_address(ip) in net]
            else:
                res.errors.append(f"fping: {r.error or r.returncode}")
        else:
            res.notes.append(f"subnet {ctx.cidr} too large for a sweep; ARP cache only")
        a = runner.run(["arp", "-an"], timeout=10)
        arp = [(ip, mac) for ip, mac in parse_arp(a.stdout, ctx.interface)
               if ipaddress.ip_address(ip) in net] if a.ok else []
        devices: dict[str, dict] = {}
        for ip in alive:
            devices[ip] = {"ip": ip, "icmp": True, "arp": False, "mac_hash": None, "randomized_mac": None}
        for ip, mac in arp:
            d = devices.setdefault(ip, {"ip": ip, "icmp": False, "arp": False, "mac_hash": None,
                                        "randomized_mac": None})
            d["arp"] = True
            d["mac_hash"] = hash_identifier(mac, self._salt)
            d["randomized_mac"] = is_locally_administered(mac)
        for ip, d in devices.items():
            d["is_gateway"] = ip == ctx.gateway
            d["is_self"] = ip == ctx.local_ip
        others = [d for d in devices.values() if not d["is_self"]]
        res.add("devices_total", len(others), "devices", source="fping + arp", n=len(others),
                detail="lower bound: sleeping or firewalled devices may not appear (excludes this Mac)")
        res.add("devices_icmp", sum(d["icmp"] for d in others), "devices", source="fping")
        res.add("devices_silent_to_ping", sum(1 for d in others if d["arp"] and not d["icmp"]), "devices",
                source="arp", detail="present in ARP cache but did not answer ICMP")
        res.add("devices_randomized_mac", sum(1 for d in others if d["randomized_mac"]), "devices",
                status=Status.ESTIMATED, source="arp", detail="locally administered MAC (private address)")
        b = runner.run(["dns-sd", "-B", "_services._dns-sd._udp", "local."], timeout=profile.devices_bonjour_s,
                       keep_output_on_timeout=True)
        types = parse_dnssd_service_types(b.stdout)
        res.add("bonjour_service_types", len(types), "types", source="dns-sd",
                detail=", ".join(types[:20]))
        res.facts["devices"] = sorted(devices.values(), key=lambda d: ipaddress.ip_address(d["ip"]))
        res.facts["bonjour_types"] = types
        return res.finish()
