"""Interface statistics: error counters and background traffic during an idle window."""

from __future__ import annotations

import time
from typing import Callable

from ..collectors.netinfo import parse_netstat_iface, parse_netstat_tcp
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext
from ..core.runner import Runner
from .base import unavailable_module

SRC = "netstat -I -b"


class InterfaceDiagnostic:
    name = "interface"
    description = "Interface error counters and background traffic on this Mac"

    def __init__(self, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self._sleep, self._clock = sleep, clock

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        if not ctx.interface:
            return unavailable_module(self.name, "no active interface")
        res = ModuleResult(self.name)
        cmd = ["netstat", "-I", ctx.interface, "-b"]
        tcp_cmd = ["netstat", "-s", "-p", "tcp"]
        r1, t1 = runner.run(cmd, timeout=10), runner.run(tcp_cmd, timeout=10)
        c0 = self._clock()
        self._sleep(profile.iface_window_s)
        r2, t2 = runner.run(cmd, timeout=10), runner.run(tcp_cmd, timeout=10)
        elapsed = max(self._clock() - c0, 1e-6)
        a = parse_netstat_iface(r1.stdout, ctx.interface) if r1.ok else None
        b = parse_netstat_iface(r2.stdout, ctx.interface) if r2.ok else None
        if not a or not b:
            res.unavailable("in_errors_total", "netstat counters unreadable", source=SRC)
            return res.finish()
        res.add("in_errors_total", b.ierrs, "errors", source=SRC, detail="since boot / link up")
        res.add("out_errors_total", b.oerrs, "errors", source=SRC, detail="since boot / link up")
        res.add("collisions_total", b.coll, "", source=SRC)
        res.add("errors_during_window", (b.ierrs - a.ierrs) + (b.oerrs - a.oerrs), "errors", source=SRC)
        res.add("idle_rx_kbps", (b.ibytes - a.ibytes) * 8 / 1000 / elapsed, "kbps", source=SRC,
                detail=f"traffic on this Mac during a {elapsed:.0f}s window before tests")
        res.add("idle_tx_kbps", (b.obytes - a.obytes) * 8 / 1000 / elapsed, "kbps", source=SRC)
        ta = parse_netstat_tcp(t1.stdout) if t1.ok else None
        tb = parse_netstat_tcp(t2.stdout) if t2.ok else None
        if ta and tb and tb[0] > 0:
            sent, retx = tb[0] - ta[0], tb[1] - ta[1]
            if sent > 0:
                res.add("tcp_retransmit_pct", 100.0 * retx / sent, "%", source="netstat -s -p tcp", n=sent)
            else:
                res.unavailable("tcp_retransmit_pct", "no TCP packets sent during window",
                                source="netstat -s -p tcp", unit="%")
        else:
            res.unavailable("tcp_retransmit_pct", "macOS reports zero TCP counters to unprivileged processes",
                            source="netstat -s -p tcp", unit="%")
        return res.finish()
