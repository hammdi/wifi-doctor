"""Translate the engine's technical messages (unavailability reasons, notes, errors).

Diagnostic modules store short English messages with each measurement. They are kept
unchanged in SQLite (raw data is never rewritten); this module maps the known ones to
translation keys. An unknown message is shown as a labelled technical detail.
"""

from __future__ import annotations

import re

from . import t

_REASONS: list[tuple[str, str]] = [
    (r"zero TCP counters", "reason.tcp_counters"),
    (r"neighbour signal strength", "reason.neighbour_rssi"),
    (r"airtime utilisation|\(CCA\)", "reason.cca"),
    (r"cross-check failed", "reason.cross_check_failed"),
    (r"networkQuality produced no result", "reason.nq_no_result"),
    (r"not reported by networkQuality", "reason.nq_not_reported"),
    (r"no ICMP replies during load", "reason.no_icmp_under_load"),
    (r"missing idle or loaded latency", "reason.missing_idle_loaded"),
    (r"no DNS servers configured", "reason.no_dns_servers"),
    (r"no successful queries", "reason.no_dns_success"),
    (r"no Wi-Fi snapshot", "reason.no_wifi_snapshot"),
    (r"signal not reported", "reason.signal_not_reported"),
    (r"ping failed", "reason.ping_failed"),
    (r"ping produced no samples|no replies received", "reason.ping_no_samples"),
    (r"traceroute failed", "reason.traceroute_failed"),
    (r"no hops parsed", "reason.no_hops"),
    (r"netstat counters unreadable", "reason.netstat_unreadable"),
    (r"no TCP packets sent", "reason.no_tcp_sent"),
    (r"has no CCA line", "reason.cca_unsupported"),
    (r"unexpected unit in wdutil", "reason.wdutil_unit"),
    (r"out of range in wdutil", "reason.wdutil_range"),
    (r"off or not associated in wdutil", "reason.wdutil_not_associated"),
    (r"absent or redacted in wdutil", "reason.wdutil_field"),
    (r"no WIFI section", "reason.wdutil_section"),
    (r"BSSID not present", "reason.bssid_absent"),
    (r"^not measured", "reason.not_measured"),
]
_NOTES: list[tuple[str, str]] = [
    (r"ICMP may be rate-limited", "dq.icmp_rate_limited"),
    (r"Routers answer pings from their CPU", "dq.router_cpu"),
    (r"dig reports server response time", "dq.dig_cache"),
    (r"do not answer traceroute probes", "dq.traceroute_stars"),
    (r"^(\d+) scan entries have an SSID", "dq.scan_suspect"),
    (r"Single snapshot", "dq.single_snapshot"),
    (r"ping summary missing", "dq.ping_summary"),
    (r"too large for a sweep", "dq.subnet_large"),
    (r"Cloudflare cross-check failed", "dq.cf_failed"),
    (r"networkQuality", "dq.nq_failed"),
]


def _match(table: list[tuple[str, str]], text: str) -> tuple[str, dict[str, str]] | None:
    for pattern, key in table:
        m = re.search(pattern, text)
        if m:
            return key, {"n": m.group(1)} if m.groups() else {}
    return None


def reason_text(detail: str | None, lang: str | None = None) -> str:
    if not detail:
        return t("reason.not_measured", lang)
    hit = _match(_REASONS, detail)
    return t(hit[0], lang, **hit[1]) if hit else t("reason.other", lang, detail=detail)


def note_text(text: str, lang: str | None = None) -> str:
    hit = _match(_NOTES, text)
    return t(hit[0], lang, **hit[1]) if hit else t("dq.other", lang, detail=text)
