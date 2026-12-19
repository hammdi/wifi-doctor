from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Callable, Sequence

import pytest

from wifi_doctor.core.config import FULL
from wifi_doctor.core.models import NetworkContext
from wifi_doctor.core.runner import CommandResult, Runner, check_allowed

FIXTURES = Path(__file__).parent / "fixtures"


def fx(name: str) -> str:
    return (FIXTURES / name).read_text()


Handler = tuple[Callable[[Sequence[str]], bool], object]


class FakeRunner(Runner):
    """Returns canned output. Still enforces the read-only allowlist so tests fail
    if a module ever tries to run a forbidden command."""

    def __init__(self, handlers: list[Handler]):
        self.handlers = handlers
        self.calls: list[tuple[str, ...]] = []

    def run(self, args, timeout=30.0, *, keep_output_on_timeout=False):
        check_allowed(args)
        self.calls.append(tuple(args))
        for pred, out in self.handlers:
            if pred(args):
                if callable(out):
                    out = out(args)
                if isinstance(out, CommandResult):
                    return out
                return CommandResult(tuple(args), 0, str(out), "", 0.01)
        return CommandResult(tuple(args), 1, "", "no fake output", 0.0, "not_found")

    def run_parallel(self, commands, timeout=30.0):
        return [self.run(c, timeout) for c in commands]

    def run_with_background(self, main, background, timeout=120.0):
        return self.run(main, timeout), [self.run(b, timeout) for b in background]


def cmd(name: str, *contains: str) -> Callable[[Sequence[str]], bool]:
    return lambda a: a[0] == name and all(c in a for c in contains)


@pytest.fixture
def ctx() -> NetworkContext:
    return NetworkContext(interface="en0", gateway="192.168.100.1", local_ip="192.168.100.21",
                          subnet_mask="255.255.255.0", cidr="192.168.100.0/24", dns_servers=["192.168.100.1"],
                          is_wifi=True, ssid="Net2-5G", os_version="15.5")


@pytest.fixture
def fast_profile():
    return replace(FULL, wifi_samples=2, wifi_sample_interval_s=0, iface_window_s=0, speed_rounds=2,
                   dns_rounds=2, dns_uncached_queries=2, dns_domains=("example.com", "apple.com"),
                   internet_targets=("1.1.1.1", "8.8.8.8"), traceroute_targets=("8.8.8.8",),
                   dns_public_resolvers=("1.1.1.1",))


def standard_handlers() -> list[Handler]:
    """A healthy-ish network resembling the audited one (bufferbloat on upload)."""
    def ping(a):
        target = a[-1]
        loaded = "-c" not in a
        if loaded and target != "192.168.100.1":
            return fx("ping_sigint_late.txt")
        return fx("ping_ok.txt")

    def dig(a):
        return fx("dig_nxdomain.txt") if a[2].startswith("wd-") else fx("dig_ok.txt")

    return [
        (cmd("ping"), ping),
        (cmd("dig"), dig),
        (cmd("system_profiler"), fx("system_profiler.json")),
        (cmd("networkQuality"), fx("networkquality_seq.json")),
        (cmd("traceroute"), fx("traceroute.txt")),
        (cmd("netstat", "-I"), fx("netstat_iface.txt")),
        (cmd("netstat", "-s"), fx("netstat_tcp_zero.txt")),
        (cmd("arp"), fx("arp.txt")),
        (cmd("fping"), CommandResult(("fping",), 1, fx("fping.txt"), "", 0.1)),
        (cmd("dns-sd"), fx("dnssd.txt")),
        (cmd("curl"), "5600000.000 200"),
        (cmd("route"), fx("route_get.txt")),
        (cmd("ipconfig", "getifaddr"), "192.168.100.21\n"),
        (cmd("ipconfig", "getoption"), "255.255.255.0\n"),
        (cmd("scutil"), fx("scutil_dns.txt")),
        (cmd("sw_vers"), "15.5\n"),
    ]


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner(standard_handlers())
