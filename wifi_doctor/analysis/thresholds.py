"""Classification thresholds.

Values follow common engineering practice for home Wi-Fi/Internet. They are
*indicative*, not absolute limits: a value just past a threshold is not
qualitatively different from one just below it, and the right limit depends on
the use (a video call tolerates less jitter than a download). They are kept in
one place so they can be reviewed, documented (docs/THRESHOLDS.md) and tuned.

Overrides: put a JSON object in ``data/thresholds.json`` (e.g. ``{"rssi_fair": -70}``).
Unknown keys and non-numeric values are ignored. Re-run ``wifi-doctor reanalyze --all``
after changing them; raw measurements are never modified.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, fields, replace

from ..core.config import data_dir

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Thresholds:
    # Wi-Fi signal (dBm / dB)
    rssi_fair: float = -67.0       # below: reduced rates likely
    rssi_weak: float = -75.0       # below: unreliable link likely
    snr_fair: float = 25.0
    snr_poor: float = 20.0
    rssi_stdev_unstable: float = 5.0
    # nearby networks overlapping the current channel (cached scan)
    overlap_low: int = 1
    overlap_medium: int = 3
    # gateway (local segment)
    gw_rtt_medium: float = 10.0
    gw_rtt_high: float = 30.0
    gw_jitter_medium: float = 5.0
    gw_spike_pct_medium: float = 5.0
    # packet loss
    loss_medium: float = 1.0
    loss_high: float = 3.0
    # internet latency / jitter
    inet_rtt_medium: float = 60.0
    inet_rtt_high: float = 120.0
    inet_jitter_medium: float = 10.0
    inet_jitter_high: float = 30.0
    # latency increase under load (bufferbloat)
    bloat_low: float = 30.0
    bloat_medium: float = 60.0
    bloat_high: float = 200.0
    bloat_critical: float = 1000.0
    lan_share_of_bloat: float = 0.5  # gateway increase / internet increase above which the queue is local
    # DNS
    dns_fail_medium: float = 2.0
    dns_fail_high: float = 10.0
    dns_uncached_medium: float = 150.0
    dns_proxy_overhead_low: float = 15.0  # system cached median minus gateway RTT
    dns_upstream_gap: float = 20.0        # system uncached median minus best public uncached median
    # throughput
    phy_efficiency: float = 0.5   # rule of thumb: usable TCP throughput ≈ 50 % of PHY rate (single client)
    plateau_cv_pct: float = 10.0  # run-to-run variation below which throughput looks capped
    noisy_cv_pct: float = 25.0
    # a short transfer (25 MB after idle) this much faster than sustained throughput suggests a burst
    # allowance; it is never used as sustained speed (M1)
    short_transfer_ratio: float = 1.25
    # TCP retransmissions (only when macOS exposes the counters) that corroborate ICMP loss
    tcp_retransmit_medium: float = 2.0
    # traceroute: persistent latency step along the path
    path_step_ms: float = 30.0
    # this Mac's own traffic during the idle window
    idle_traffic_kbps: float = 1000.0
    # --- indicative levels used only to *explain* a value (good / acceptable / concerning) ---
    # They describe typical home use (browsing, streaming, video calls, gaming); they are not
    # pass/fail limits and do not change the findings above.
    ex_plan_good_pct: float = 90.0        # sustained speed vs subscribed plan
    ex_plan_acceptable_pct: float = 70.0
    ex_inet_rtt_good: float = 30.0        # idle RTT to a nearby Internet server
    ex_gw_rtt_good: float = 5.0           # idle RTT to the router over Wi-Fi
    ex_jitter_good: float = 5.0
    ex_loss_good: float = 0.5
    ex_dns_uncached_good: float = 50.0
    ex_dns_cached_good: float = 20.0
    ex_dns_cached_acceptable: float = 50.0
    ex_cca_good: float = 30.0
    ex_cca_acceptable: float = 60.0
    ex_tcp_retx_good: float = 1.0


DEFAULT = Thresholds()


def overrides_path():
    return data_dir() / "thresholds.json"


def load_thresholds() -> Thresholds:
    """Defaults plus the user's numeric overrides from data/thresholds.json (if any)."""
    try:
        raw = json.loads(overrides_path().read_text())
    except (OSError, ValueError):
        return DEFAULT
    if not isinstance(raw, dict):
        return DEFAULT
    known = {f.name for f in fields(Thresholds)}
    clean = {k: float(v) for k, v in raw.items()
             if k in known and isinstance(v, (int, float)) and not isinstance(v, bool)}
    ignored = set(raw) - set(clean)
    if ignored:
        log.warning("thresholds.json: ignored keys %s", sorted(ignored))
    return replace(DEFAULT, **clean) if clean else DEFAULT
