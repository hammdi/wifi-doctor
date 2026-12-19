from __future__ import annotations

import re
from dataclasses import dataclass, field

_REPLY = re.compile(r"icmp_seq=(\d+)\s+ttl=\d+\s+time=([\d.]+)\s*ms")
_TIMEOUT = re.compile(r"Request timeout for icmp_seq (\d+)")
_SUMMARY = re.compile(r"(\d+) packets transmitted, (\d+) (?:packets )?received")
_HEADER = re.compile(r"^PING (\S+) \(([\d.]+)\)")


@dataclass
class PingResult:
    target: str
    sent: int
    received: int
    rtts: list[float] = field(default_factory=list)  # received RTTs in sequence order
    timeouts: list[int] = field(default_factory=list)
    has_summary: bool = False

    @property
    def loss_pct(self) -> float | None:
        if self.sent <= 0:
            return None
        return 100.0 * (self.sent - min(self.received, self.sent)) / self.sent


def ping_command(target: str, count: int | None, interval_s: float = 0.2, wait_ms: int = 1000) -> list[str]:
    cmd = ["ping", "-n", "-i", f"{interval_s:g}", "-W", str(wait_ms)]
    if count is not None:
        cmd += ["-c", str(count)]
    return cmd + [target]


def parse_ping(text: str, target: str = "") -> PingResult:
    by_seq: dict[int, float] = {}
    timeouts: set[int] = set()
    for line in text.splitlines():
        if "(DUP!)" in line:
            continue
        m = _REPLY.search(line)
        if m:
            by_seq.setdefault(int(m.group(1)), float(m.group(2)))
            continue
        m = _TIMEOUT.search(line)
        if m:
            timeouts.add(int(m.group(1)))
        if not target:
            h = _HEADER.match(line.strip())
            if h:
                target = h.group(2)
    # a "timeout" later answered (late reply) counts as received
    timeouts -= set(by_seq)
    rtts = [by_seq[s] for s in sorted(by_seq)]
    s = _SUMMARY.search(text)
    if s:
        sent, received = int(s.group(1)), int(s.group(2))
        # SIGINT-terminated runs count a packet still in flight as lost; ignore it
        seen = set(by_seq) | timeouts
        if seen and sent > max(seen) + 1:
            sent = max(seen) + 1
        received = min(received, sent)
        return PingResult(target, sent, received, rtts, sorted(timeouts), True)
    seen = set(by_seq) | timeouts
    sent = (max(seen) + 1) if seen else 0
    return PingResult(target, sent, len(by_seq), rtts, sorted(timeouts), False)
