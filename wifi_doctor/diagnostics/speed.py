"""Download/upload throughput and bufferbloat (latency under load).

Each round:
  1. idle ICMP baseline to the gateway and an Internet target;
  2. download-only `networkQuality` while ICMP runs to both targets;
  3. upload-only `networkQuality` while ICMP runs to both targets;
  4. optional *short* single-stream HTTP download (25 MB) from Cloudflare.

Sustained vs short transfers (M1): networkQuality saturates the line for several seconds with
many streams, so its figure is the *sustained* throughput. The Cloudflare transfer is short and
starts after an idle period; on rate-limited lines it can ride an ISP burst allowance and run
much faster than the sustained rate. It is stored as a short-transfer indicator
(``cf_single_stream_mbps``, kept for compatibility) and never used as sustained speed.

Comparing the gateway and Internet RTT increase under load localises the queue:
if the gateway RTT rises too, the queue is on this Mac / Wi-Fi / router LAN side;
if only the Internet RTT rises, it is at the router's WAN side or beyond.
"""

from __future__ import annotations

from ..collectors.networkquality import NQResult, nq_command, parse_networkquality, rpm_to_ms
from ..collectors.ping import PingResult, parse_ping, ping_command
from ..core import stats
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext, Status
from ..core.runner import Runner
from .base import unavailable_module

NQ_SRC = "networkQuality"
CF_URL = "https://speed.cloudflare.com/__down?bytes={n}"

GRADES = [(5, "A+"), (30, "A"), (60, "B"), (200, "C"), (400, "D")]


def bufferbloat_grade(increase_ms: float | None) -> str | None:
    if increase_ms is None:
        return None
    for limit, grade in GRADES:
        if increase_ms < limit:
            return grade
    return "F"


class SpeedDiagnostic:
    name = "speed"
    description = "Throughput (networkQuality) and latency under load (bufferbloat)"

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        if not ctx.gateway:
            return unavailable_module(self.name, "no default route")
        res = ModuleResult(self.name)
        inet = profile.internet_targets[0]
        targets = {"gateway": ctx.gateway, "internet": inet}
        nq: list[tuple[str, NQResult]] = []
        icmp: dict[tuple[str, str], list[PingResult]] = {}
        cf: list[float] = []
        cf_seconds: list[float] = []

        for rnd in range(profile.speed_rounds):
            idle = runner.run_parallel([ping_command(h, 15, 0.2) for h in targets.values()], timeout=20)
            for key, r in zip(targets, idle):
                icmp.setdefault(("idle", key), []).append(parse_ping(r.stdout, key))
            for phase, dl, ul in (("download", True, False), ("upload", False, True)):
                bg = [ping_command(h, None, 0.2, wait_ms=5000) for h in targets.values()]
                main, bgr = runner.run_with_background(nq_command(ctx.interface, download=dl, upload=ul), bg,
                                                       timeout=120)
                if main.error or not main.stdout.strip():
                    res.errors.append(f"round {rnd + 1} {phase}: networkQuality {main.error or 'no output'}")
                    continue
                parsed = parse_networkquality(main.stdout)
                if parsed.error:
                    res.errors.append(f"round {rnd + 1} {phase}: {parsed.error}")
                nq.append((phase, parsed))
                for key, r in zip(targets, bgr):
                    icmp.setdefault((phase, key), []).append(parse_ping(r.stdout, key))
            if profile.speed_cross_check:
                r = runner.run(["curl", "-s", "-o", "/dev/null", "--max-time", "30", "-w",
                                "%{speed_download} %{http_code} %{time_total}",
                                CF_URL.format(n=profile.cross_check_bytes)], timeout=40)
                parts = r.stdout.split()
                if r.ok and len(parts) >= 2 and parts[1] == "200":
                    cf.append(float(parts[0]) * 8 / 1e6)
                    if len(parts) >= 3:
                        cf_seconds.append(float(parts[2]))
                else:
                    res.errors.append(f"round {rnd + 1}: Cloudflare cross-check failed ({r.error or r.stdout})")

        self._throughput(res, nq, profile)
        self._loaded_latency(res, nq, icmp)
        if profile.speed_cross_check:
            if cf:
                res.add("cf_single_stream_mbps", stats.median(cf), "Mbps", source="curl speed.cloudflare.com",
                        samples=cf, detail=f"short transfer: {profile.cross_check_bytes // 1_000_000} MB, one TCP "
                                           "stream, after idle; burst-sensitive, not sustained throughput")
                res.facts["short_transfer"] = {"bytes": profile.cross_check_bytes, "seconds": cf_seconds,
                                               "kind": "short", "server": "speed.cloudflare.com"}
            else:
                res.unavailable("cf_single_stream_mbps", "cross-check failed", source="curl", unit="Mbps")
        res.facts["endpoints"] = sorted({p.endpoint for _, p in nq if p.endpoint})
        res.facts["sustained"] = {"tool": NQ_SRC, "kind": "sustained", "streams": "multi"}
        res.facts["rounds"] = profile.speed_rounds
        res.facts["icmp_internet_target"] = inet
        return res.finish()

    def _throughput(self, res: ModuleResult, nq: list[tuple[str, NQResult]], profile: Profile) -> None:
        dl = [p.dl_mbps for ph, p in nq if ph == "download" and p.dl_mbps]
        ul = [p.ul_mbps for ph, p in nq if ph == "upload" and p.ul_mbps]
        for metric, vals in (("download_mbps", dl), ("upload_mbps", ul)):
            if vals:
                res.add(metric, stats.median(vals), "Mbps", source=NQ_SRC, samples=vals,
                        detail=f"median of {len(vals)} round(s), multi-stream")
                if len(vals) >= 2:
                    res.add(metric.replace("_mbps", "_cv_pct"), 100 * (stats.cv(vals) or 0), "%", source=NQ_SRC,
                            n=len(vals), detail="run-to-run variability")
            else:
                res.unavailable(metric, "networkQuality produced no result", source=NQ_SRC, unit="Mbps")
        for metric, vals in (
            ("dl_responsiveness_rpm", [p.dl_rpm or p.rpm for ph, p in nq if ph == "download" and (p.dl_rpm or p.rpm)]),
            ("ul_responsiveness_rpm", [p.ul_rpm or p.rpm for ph, p in nq if ph == "upload" and (p.ul_rpm or p.rpm)]),
            ("base_rtt_ms", [p.base_rtt_ms for _, p in nq if p.base_rtt_ms]),
            ("nq_loaded_dl_rtt_ms", [p.loaded_dl_rtt_ms for _, p in nq if p.loaded_dl_rtt_ms]),
            ("nq_loaded_ul_rtt_ms", [p.loaded_ul_rtt_ms for _, p in nq if p.loaded_ul_rtt_ms]),
            ("nq_idle_handshake_ms", [p.idle_handshake_ms for _, p in nq if p.idle_handshake_ms]),
            ("nq_new_conn_dl_handshake_ms",
             [p.foreign_dl_handshake_ms for ph, p in nq if ph == "download" and p.foreign_dl_handshake_ms]),
            ("nq_new_conn_ul_handshake_ms",
             [p.foreign_ul_handshake_ms for ph, p in nq if ph == "upload" and p.foreign_ul_handshake_ms]),
        ):
            unit = "RPM" if metric.endswith("rpm") else "ms"
            if vals:
                detail = {
                    "nq_loaded_dl_rtt_ms": "in-flow latency on the loaded connections (includes endpoint buffers)",
                    "nq_loaded_ul_rtt_ms": "in-flow latency on the loaded connections (includes endpoint buffers)",
                    "nq_idle_handshake_ms": "TCP handshake to the test server, idle",
                    "nq_new_conn_dl_handshake_ms": "TCP handshake of new connections during download",
                    "nq_new_conn_ul_handshake_ms": "TCP handshake of new connections during upload",
                }.get(metric, "")
                if unit == "RPM":
                    detail = f"≈ {rpm_to_ms(stats.median(vals)):.0f} ms per round trip under load"
                res.add(metric, stats.median(vals), unit, source=NQ_SRC, samples=vals, detail=detail)
            else:
                res.unavailable(metric, "not reported by networkQuality", source=NQ_SRC, unit=unit)

    def _loaded_latency(self, res: ModuleResult, nq, icmp: dict[tuple[str, str], list[PingResult]]) -> None:
        def pooled(key) -> list[float]:
            return [x for p in icmp.get(key, []) for x in p.rtts]

        worst: float | None = None
        for target in ("gateway", "internet"):
            idle = pooled(("idle", target))
            idle_med = stats.median(idle)
            if idle:
                res.add("idle_rtt_ms", idle_med, "ms", source="ping (ICMP)", target=target, samples=idle)
            for phase in ("download", "upload"):
                loaded = pooled((phase, target))
                key = "dl" if phase == "download" else "ul"
                if not loaded:
                    res.unavailable(f"loaded_{key}_rtt_ms", "no ICMP replies during load", source="ping (ICMP)",
                                    target=target, unit="ms")
                    continue
                med = stats.median(loaded)
                res.add(f"loaded_{key}_rtt_ms", med, "ms", source="ping (ICMP) during networkQuality",
                        target=target, samples=loaded)
                res.add(f"loaded_{key}_rtt_p95_ms", stats.percentile(loaded, 95), "ms",
                        source="ping (ICMP) during networkQuality", target=target, n=len(loaded))
                sent = sum(p.sent for p in icmp[(phase, target)])
                recv = sum(p.received for p in icmp[(phase, target)])
                res.add(f"loaded_{key}_loss_pct", stats.loss_pct(sent, recv), "%", source="ping (ICMP)",
                        target=target, n=sent)
                if idle_med is not None:
                    inc = med - idle_med
                    res.add(f"latency_increase_{key}_ms", inc, "ms", status=Status.MEASURED,
                            source="loaded - idle median RTT", target=target)
        # Network-queue latency increase: worst of the two independent probes that
        # travel through network queues but not through the loaded flows' own buffers.
        for key, phase, attr in (("dl", "download", "foreign_dl_handshake_ms"),
                                 ("ul", "upload", "foreign_ul_handshake_ms")):
            per_round = [getattr(p, attr) - p.idle_handshake_ms for ph, p in nq
                         if ph == phase and getattr(p, attr) is not None and p.idle_handshake_ms is not None]
            tcp_inc = stats.median(per_round)
            if tcp_inc is not None:
                res.add(f"new_conn_increase_{key}_ms", tcp_inc, "ms", source="networkQuality handshakes",
                        samples=per_round, detail="loaded - idle TCP handshake time, new connections")
            icmp_inc = res.value(f"latency_increase_{key}_ms", "internet")
            cands = [x for x in (icmp_inc, tcp_inc) if x is not None]
            if cands:
                net_inc = max(cands)
                res.add(f"network_increase_{key}_ms", net_inc, "ms", status=Status.ESTIMATED,
                        source="max(ICMP, new-connection handshake) increase",
                        detail="latency added by network queues while loaded")
                worst = net_inc if worst is None else max(worst, net_inc)
        grade = bufferbloat_grade(worst)
        if grade:
            res.add("bufferbloat_grade", grade, "", status=Status.ESTIMATED, source="derived",
                    detail=f"worst network-queue latency increase under load: {worst:.0f} ms "
                           "(scale: <5 A+, <30 A, <60 B, <200 C, <400 D, else F)")
        else:
            res.unavailable("bufferbloat_grade", "missing idle or loaded latency", source="derived")
