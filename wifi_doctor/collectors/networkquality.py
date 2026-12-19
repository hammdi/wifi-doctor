"""Parser for `networkQuality -c` (Apple's built-in throughput/responsiveness test)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..core import stats


@dataclass
class NQResult:
    dl_mbps: float | None = None
    ul_mbps: float | None = None
    dl_rpm: float | None = None
    ul_rpm: float | None = None
    rpm: float | None = None
    base_rtt_ms: float | None = None
    idle_h2_rtt_ms: float | None = None
    loaded_dl_rtt_ms: float | None = None  # median latency on the loaded connections, download phase
    loaded_ul_rtt_ms: float | None = None
    loaded_dl_p90_ms: float | None = None
    loaded_ul_p90_ms: float | None = None
    # TCP handshake time of *new* connections: idle vs while the link is loaded.
    # New connections only see network queues (not the loaded flows' own buffers).
    idle_handshake_ms: float | None = None
    foreign_dl_handshake_ms: float | None = None
    foreign_ul_handshake_ms: float | None = None
    endpoint: str | None = None
    interface: str | None = None
    flows: dict[str, int] = field(default_factory=dict)
    error: str | None = None


def nq_command(interface: str | None, *, download: bool = True, upload: bool = True) -> list[str]:
    cmd = ["networkQuality", "-c"]
    if download and not upload:
        cmd.append("-u")
    elif upload and not download:
        cmd.append("-d")
    else:
        cmd.append("-s")
    if interface:
        cmd += ["-I", interface]
    return cmd


def _mbps(bps) -> float | None:
    return float(bps) / 1e6 if isinstance(bps, (int, float)) and bps > 0 else None


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) else None


def parse_networkquality(text: str) -> NQResult:
    try:
        d = json.loads(text)
    except (json.JSONDecodeError, TypeError) as e:
        return NQResult(error=f"invalid JSON from networkQuality: {e}")
    if not isinstance(d, dict):
        return NQResult(error="unexpected networkQuality output")
    r = NQResult(
        dl_mbps=_mbps(d.get("dl_throughput")),
        ul_mbps=_mbps(d.get("ul_throughput")),
        dl_rpm=_num(d.get("dl_responsiveness")),
        ul_rpm=_num(d.get("ul_responsiveness")),
        rpm=_num(d.get("responsiveness")),
        base_rtt_ms=_num(d.get("base_rtt")),
        idle_h2_rtt_ms=stats.median(d.get("il_h2_req_resp") or []),
        endpoint=d.get("test_endpoint"),
        interface=d.get("interface_name"),
        flows={k: int(d[k]) for k in ("dl_flows", "ul_flows") if isinstance(d.get(k), (int, float))},
        error=d.get("error_code") and str(d.get("error_code")),
    )
    dl = d.get("lud_self_dl_h2_req_resp") or []
    ul = d.get("lud_self_ul_h2_req_resp") or []
    r.loaded_dl_rtt_ms, r.loaded_dl_p90_ms = stats.median(dl), stats.percentile(dl, 90)
    r.loaded_ul_rtt_ms, r.loaded_ul_p90_ms = stats.median(ul), stats.percentile(ul, 90)
    r.idle_handshake_ms = stats.median(d.get("il_tcp_handshake_443") or [])
    r.foreign_dl_handshake_ms = stats.median(d.get("lud_foreign_dl_tcp_handshake_443") or [])
    r.foreign_ul_handshake_ms = stats.median(d.get("lud_foreign_ul_tcp_handshake_443") or [])
    return r


def rpm_to_ms(rpm: float | None) -> float | None:
    """Round-trips-per-minute -> equivalent per-round-trip latency in ms."""
    return 60000.0 / rpm if rpm else None
