"""Parsers for route, ipconfig, scutil, netstat, arp, fping and dns-sd output."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

# --- route -n get default ---------------------------------------------------


def parse_route_get(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            k = k.strip()
            if k in {"gateway", "interface", "destination"}:
                out[k] = v.strip()
    return out


# --- scutil --dns -----------------------------------------------------------


def parse_scutil_dns(text: str) -> list[str]:
    """Nameservers of the default (non-scoped, domain-less) resolvers, in order."""
    servers: list[str] = []
    in_scoped = False
    block: list[str] = []
    blocks: list[tuple[bool, list[str]]] = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("DNS configuration (for scoped queries)"):
            in_scoped = True
        if s.startswith("resolver #"):
            if block:
                blocks.append((in_scoped, block))
            block = []
        block.append(s)
    if block:
        blocks.append((in_scoped, block))
    for scoped, b in blocks:
        if any(x.startswith("domain") for x in b):
            continue
        for x in b:
            m = re.match(r"nameserver\[\d+\]\s*:\s*(\S+)", x)
            if m and m.group(1) not in servers:
                servers.append(m.group(1))
        if servers and not scoped:
            break
    return servers


# --- netstat -I <if> -b -----------------------------------------------------


@dataclass
class IfaceCounters:
    ipkts: int
    ierrs: int
    ibytes: int
    opkts: int
    oerrs: int
    obytes: int
    coll: int


def parse_netstat_iface(text: str, interface: str) -> IfaceCounters | None:
    for line in text.splitlines():
        cols = line.split()
        if len(cols) >= 11 and cols[0] == interface and cols[2].startswith("<Link#"):
            try:
                return IfaceCounters(int(cols[4]), int(cols[5]), int(cols[6]), int(cols[7]),
                                     int(cols[8]), int(cols[9]), int(cols[10]))
            except ValueError:
                return None
    return None


_TCP_SENT = re.compile(r"^\s*(\d+) packets? sent", re.M)
_TCP_RETX = re.compile(r"(\d+) data packets? \(\d+ bytes?\) retransmitted")


def parse_netstat_tcp(text: str) -> tuple[int, int] | None:
    """(packets_sent, data_packets_retransmitted); None if unparseable."""
    a, b = _TCP_SENT.search(text), _TCP_RETX.search(text)
    if not a or not b:
        return None
    return int(a.group(1)), int(b.group(1))


# --- arp -an ----------------------------------------------------------------

_ARP = re.compile(r"\(([\d.]+)\) at ([0-9a-fA-F:]+) on (\S+)")


def parse_arp(text: str, interface: str | None = None) -> list[tuple[str, str]]:
    """(ip, mac) pairs; skips incomplete, broadcast and multicast entries."""
    out: list[tuple[str, str]] = []
    for line in text.splitlines():
        m = _ARP.search(line)
        if not m:
            continue
        ip, mac, iface = m.groups()
        if interface and iface != interface:
            continue
        if mac.lower() == "ff:ff:ff:ff:ff:ff":
            continue
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.is_multicast or ip.endswith(".255"):
            continue
        out.append((ip, mac))
    return out


# --- fping -a ---------------------------------------------------------------


def parse_fping_alive(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        s = line.strip().split()
        if s and re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", s[0]):
            out.append(s[0])
    return out


# --- dns-sd -B _services._dns-sd._udp ---------------------------------------

_DNSSD = re.compile(r"^\S+\s+Add\s+\d+\s+(\d+)\s+\S+\s+(_\w+)\.local\.\s+(\S+)")


def parse_dnssd_service_types(text: str) -> list[str]:
    """Distinct Bonjour service types advertised on the LAN (e.g. _airplay._tcp)."""
    types: list[str] = []
    for line in text.splitlines():
        m = _DNSSD.match(line.strip())
        if m:
            t = f"{m.group(3)}.{m.group(2)}"
            if t not in types:
                types.append(t)
    return types


def cidr_from(ip: str, mask: str) -> str | None:
    try:
        return str(ipaddress.ip_interface(f"{ip}/{mask}").network)
    except ValueError:
        return None
