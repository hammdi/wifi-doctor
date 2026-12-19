from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

from ..core import stats

_HOP = re.compile(r"^\s*(\d+)\s+(.*)$")
_IP = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_RTT = re.compile(r"^([\d.]+)$")


@dataclass
class Hop:
    number: int
    probes: list[tuple[str | None, float | None]] = field(default_factory=list)

    @property
    def ips(self) -> list[str]:
        seen: list[str] = []
        for ip, _ in self.probes:
            if ip and ip not in seen:
                seen.append(ip)
        return seen

    @property
    def rtts(self) -> list[float]:
        return [r for _, r in self.probes if r is not None]

    @property
    def median_ms(self) -> float | None:
        return stats.median(self.rtts)

    @property
    def lost(self) -> int:
        return sum(1 for _, r in self.probes if r is None)

    @property
    def private(self) -> bool:
        return bool(self.ips) and all(ipaddress.ip_address(i).is_private for i in self.ips)


def traceroute_command(target: str, max_hops: int = 20, queries: int = 3, wait_s: int = 2) -> list[str]:
    return ["traceroute", "-n", "-q", str(queries), "-w", str(wait_s), "-m", str(max_hops), target]


def _consume(tokens: list[str], hop: Hop, current_ip: str | None) -> str | None:
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t == "*":
            hop.probes.append((current_ip, None))
        elif _IP.match(t):
            current_ip = t
        elif _RTT.match(t) and i + 1 < len(tokens) and tokens[i + 1] == "ms":
            hop.probes.append((current_ip, float(t)))
            i += 1
        # annotations such as !H, !N, !X are ignored
        i += 1
    return current_ip


def parse_traceroute(text: str) -> list[Hop]:
    hops: list[Hop] = []
    current_ip: str | None = None
    for line in text.splitlines():
        if line.startswith("traceroute"):
            continue
        m = _HOP.match(line)
        if m and not _IP.match(line.strip().split()[0]):
            hop = Hop(int(m.group(1)))
            hops.append(hop)
            current_ip = _consume(m.group(2).split(), hop, None)
        elif hops and line.strip():
            # continuation line: another router answered for the same hop
            current_ip = _consume(line.split(), hops[-1], current_ip)
    return hops


def persistent_increases(hops: list[Hop]) -> list[tuple[int, float]]:
    """Latency added at each hop that persists to the destination.

    Intermediate routers often answer ICMP slowly (control-plane deprioritisation),
    so a single slow hop is not evidence of delay. Using the minimum median of each
    hop and all later hops removes such artefacts: only latency that every later
    hop also experiences is attributed to a segment.
    """
    meds = [h.median_ms for h in hops]
    floors: list[float | None] = []
    for i in range(len(meds)):
        later = [m for m in meds[i:] if m is not None]
        floors.append(min(later) if later else None)
    out: list[tuple[int, float]] = []
    prev = 0.0
    for hop, f, med in zip(hops, floors, meds):
        if f is None or med is None:  # silent hops ('* * *') cannot be blamed for a step
            continue
        out.append((hop.number, max(0.0, f - prev)))
        prev = max(prev, f)
    return out
