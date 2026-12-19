"""Read-only command execution.

All external commands go through `Runner`. It only executes an explicit allowlist
of macOS tools, with argument checks that reject any sub-command able to change
system or network state (e.g. `route add`, `arp -d`, `dns-sd -R`). v1 of WiFi
Doctor never modifies configuration; this guard makes that a code-level property.
Commands never go through a shell.
"""

from __future__ import annotations

import ipaddress
import logging
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Sequence

from .privacy import redact

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int | None
    stdout: str
    stderr: str
    duration_s: float
    error: str | None = None  # "timeout" | "not_found" | "forbidden" | "exception: ..."

    @property
    def ok(self) -> bool:
        return self.error is None and self.returncode == 0


class ReadOnlyViolation(PermissionError):
    pass


def _any_of(args: Sequence[str], forbidden: set[str]) -> bool:
    return any(a in forbidden for a in args)


def _ping_ok(a: Sequence[str]) -> bool:
    return not _any_of(a, {"-f"})  # no flood


def _nq_ok(a: Sequence[str]) -> bool:
    return not _any_of(a, {"-S", "-k"})  # no server mode, keep TLS validation


def _sp_ok(a: Sequence[str]) -> bool:
    return all(x.startswith("SP") or x in {"-json", "-detailLevel", "mini", "basic", "full"} for x in a)


def _arp_ok(a: Sequence[str]) -> bool:
    return set(a) <= {"-a", "-n", "-an", "-na", "-l", "-i", "-x"} or (len(a) >= 2 and a[0] == "-i")


def _dnssd_ok(a: Sequence[str]) -> bool:
    return len(a) >= 2 and a[0] == "-B"


def _route_ok(a: Sequence[str]) -> bool:
    rest = [x for x in a if x != "-n"]
    return bool(rest) and rest[0] == "get"


def _scutil_ok(a: Sequence[str]) -> bool:
    return len(a) == 1 and a[0] in {"--dns", "--proxy", "--nwi"}


def _ipconfig_ok(a: Sequence[str]) -> bool:
    return bool(a) and a[0] in {"getifaddr", "getoption", "getsummary", "getpacket", "getv6packet", "ifcount"}


_CURL_FORBIDDEN = {"-X", "--request", "-d", "--data", "--data-binary", "--data-raw", "-F", "--form",
                   "-T", "--upload-file", "-K", "--config", "-O", "--remote-name"}


def _curl_ok(a: Sequence[str]) -> bool:
    if _any_of(a, _CURL_FORBIDDEN):
        return False
    urls = [x for x in a if x.startswith("http")]
    if len(urls) != 1 or not urls[0].startswith("https://speed.cloudflare.com/__down"):
        return False
    for i, x in enumerate(a):
        if x in {"-o", "--output"} and (i + 1 >= len(a) or a[i + 1] != "/dev/null"):
            return False
    return True


_FPING_VALUE_OPTS = {"-r", "-t", "-i", "-c", "-C", "-p", "-b", "-B", "-O", "-H", "-Q"}
_FPING_MIN_PREFIX = 22  # at most 1024 addresses per sweep


def _local_target(x: str) -> bool:
    try:
        net = ipaddress.ip_network(x, strict=False)
    except ValueError:
        return False
    return net.version == 4 and net.prefixlen >= _FPING_MIN_PREFIX and (net.is_private or net.is_link_local) \
        and not net.is_loopback


def _fping_ok(a: Sequence[str]) -> bool:
    """fping may only probe private/link-local IPv4 addresses (the local subnet), never external networks."""
    if _any_of(a, {"-f", "--file"}):  # targets from a file would bypass the check
        return False
    targets, i = [], 0
    while i < len(a):
        x = a[i]
        if x in _FPING_VALUE_OPTS:
            i += 2
            continue
        if x == "-g":
            if i + 1 >= len(a):
                return False
            targets.append(a[i + 1])
            i += 2
            continue
        if not x.startswith("-"):
            targets.append(x)
        i += 1
    return bool(targets) and all(_local_target(t) for t in targets)


def _always(_: Sequence[str]) -> bool:
    return True


# name -> (absolute path, argument validator)
ALLOWED: dict[str, tuple[str, Callable[[Sequence[str]], bool]]] = {
    "ping": ("/sbin/ping", _ping_ok),
    "networkQuality": ("/usr/bin/networkQuality", _nq_ok),
    "system_profiler": ("/usr/sbin/system_profiler", _sp_ok),
    "dig": ("/usr/bin/dig", _always),
    "traceroute": ("/usr/sbin/traceroute", _always),
    "netstat": ("/usr/sbin/netstat", _always),
    "arp": ("/usr/sbin/arp", _arp_ok),
    "fping": ("/usr/bin/fping", _fping_ok),
    "dns-sd": ("/usr/bin/dns-sd", _dnssd_ok),
    "route": ("/sbin/route", _route_ok),
    "scutil": ("/usr/sbin/scutil", _scutil_ok),
    "ipconfig": ("/usr/sbin/ipconfig", _ipconfig_ok),
    "curl": ("/usr/bin/curl", _curl_ok),
    "sw_vers": ("/usr/bin/sw_vers", _always),
}


def check_allowed(args: Sequence[str]) -> list[str]:
    """Return the argv with an absolute executable path, or raise ReadOnlyViolation."""
    if not args:
        raise ReadOnlyViolation("empty command")
    name, rest = args[0], list(args[1:])
    if name not in ALLOWED:
        raise ReadOnlyViolation(f"command not in read-only allowlist: {name}")
    path, validator = ALLOWED[name]
    if not validator(rest):
        raise ReadOnlyViolation(f"arguments rejected by read-only guard: {name} {' '.join(rest)}")
    return [path, *rest]


class Runner:
    """Executes allowlisted commands. Subclass/fake it in tests."""

    def run(self, args: Sequence[str], timeout: float = 30.0, *, keep_output_on_timeout: bool = False) -> CommandResult:
        try:
            argv = check_allowed(args)
        except ReadOnlyViolation as e:
            log.error("blocked: %s", e)
            return CommandResult(tuple(args), None, "", str(e), 0.0, "forbidden")
        log.debug("run: %s", redact(" ".join(args)))
        start = time.monotonic()
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    stdin=subprocess.DEVNULL)
        except FileNotFoundError:
            return CommandResult(tuple(args), None, "", "not found", 0.0, "not_found")
        try:
            out, err = proc.communicate(timeout=timeout)
            return CommandResult(tuple(args), proc.returncode, out, err, time.monotonic() - start)
        except subprocess.TimeoutExpired:
            proc.send_signal(signal.SIGINT)
            try:
                out, err = proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate()
            dur = time.monotonic() - start
            if keep_output_on_timeout:
                return CommandResult(tuple(args), proc.returncode, out or "", err or "", dur)
            return CommandResult(tuple(args), proc.returncode, out or "", err or "", dur, "timeout")

    def run_parallel(self, commands: Sequence[Sequence[str]], timeout: float = 30.0) -> list[CommandResult]:
        if not commands:
            return []
        with ThreadPoolExecutor(max_workers=min(8, len(commands))) as pool:
            return list(pool.map(lambda c: self.run(c, timeout), commands))

    def run_with_background(self, main: Sequence[str], background: Sequence[Sequence[str]],
                            timeout: float = 120.0) -> tuple[CommandResult, list[CommandResult]]:
        """Run `main` while `background` commands (e.g. continuous ping) run alongside.

        Background commands are stopped with SIGINT once `main` ends, so tools like
        ping print their summary. Used to measure latency under load.
        """
        procs: list[tuple[list[str], subprocess.Popen | None, float]] = []
        for cmd in background:
            try:
                argv = check_allowed(cmd)
                procs.append((list(cmd), subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                          text=True, stdin=subprocess.DEVNULL), time.monotonic()))
            except (ReadOnlyViolation, FileNotFoundError) as e:
                log.error("background command not started: %s", e)
                procs.append((list(cmd), None, time.monotonic()))
        try:
            main_res = self.run(main, timeout)
        finally:
            bg_results: list[CommandResult] = []
            for cmd, p, t0 in procs:
                if p is None:
                    bg_results.append(CommandResult(tuple(cmd), None, "", "not started", 0.0, "forbidden"))
                    continue
                p.send_signal(signal.SIGINT)
                try:
                    out, err = p.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    out, err = p.communicate()
                bg_results.append(CommandResult(tuple(cmd), p.returncode, out or "", err or "", time.monotonic() - t0))
        return main_res, bg_results
