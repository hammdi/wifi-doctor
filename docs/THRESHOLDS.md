# WiFi Doctor: thresholds

Indicative levels for a typical home connection, not pass/fail limits. Source: `wifi_doctor/analysis/thresholds.py`.

To change one, put a JSON object in `data/thresholds.json`, for example `{"rssi_fair": -70}`, then run
`.venv/bin/wifi-doctor reanalyze --all`. Stored measurements are never modified.


**Wi-Fi signal (dBm / dB)**

| Key | Default | Note |
|---|---|---|
| `rssi_fair` | -67.0 | below: reduced rates likely |
| `rssi_weak` | -75.0 | below: unreliable link likely |
| `snr_fair` | 25.0 |  |
| `snr_poor` | 20.0 |  |
| `rssi_stdev_unstable` | 5.0 |  |

**Nearby networks overlapping the current channel (cached scan)**

| Key | Default | Note |
|---|---|---|
| `overlap_low` | 1 |  |
| `overlap_medium` | 3 |  |

**Gateway (local segment)**

| Key | Default | Note |
|---|---|---|
| `gw_rtt_medium` | 10.0 |  |
| `gw_rtt_high` | 30.0 |  |
| `gw_jitter_medium` | 5.0 |  |
| `gw_spike_pct_medium` | 5.0 |  |

**Packet loss**

| Key | Default | Note |
|---|---|---|
| `loss_medium` | 1.0 |  |
| `loss_high` | 3.0 |  |

**Internet latency / jitter**

| Key | Default | Note |
|---|---|---|
| `inet_rtt_medium` | 60.0 |  |
| `inet_rtt_high` | 120.0 |  |
| `inet_jitter_medium` | 10.0 |  |
| `inet_jitter_high` | 30.0 |  |

**Latency increase under load (bufferbloat)**

| Key | Default | Note |
|---|---|---|
| `bloat_low` | 30.0 |  |
| `bloat_medium` | 60.0 |  |
| `bloat_high` | 200.0 |  |
| `bloat_critical` | 1000.0 |  |
| `lan_share_of_bloat` | 0.5 | gateway increase / internet increase above which the queue is local |

**DNS**

| Key | Default | Note |
|---|---|---|
| `dns_fail_medium` | 2.0 |  |
| `dns_fail_high` | 10.0 |  |
| `dns_uncached_medium` | 150.0 |  |
| `dns_proxy_overhead_low` | 15.0 | system cached median minus gateway RTT |
| `dns_upstream_gap` | 20.0 | system uncached median minus best public uncached median |

**Throughput**

| Key | Default | Note |
|---|---|---|
| `phy_efficiency` | 0.5 | rule of thumb: usable TCP throughput ≈ 50 % of PHY rate (single client) |
| `plateau_cv_pct` | 10.0 | run-to-run variation below which throughput looks capped |
| `noisy_cv_pct` | 25.0 |  |

**A short transfer (25 MB after idle) this much faster than sustained throughput suggests a burst allowance; it is never used as sustained speed (M1)**

| Key | Default | Note |
|---|---|---|
| `short_transfer_ratio` | 1.25 |  |

**TCP retransmissions (only when macOS exposes the counters) that corroborate ICMP loss**

| Key | Default | Note |
|---|---|---|
| `tcp_retransmit_medium` | 2.0 |  |

**Traceroute: persistent latency step along the path**

| Key | Default | Note |
|---|---|---|
| `path_step_ms` | 30.0 |  |

**This Mac's own traffic during the idle window**

| Key | Default | Note |
|---|---|---|
| `idle_traffic_kbps` | 1000.0 |  |

**Indicative levels used only to *explain* a value (good / acceptable / concerning) They describe typical home use (browsing, streaming, video calls, gaming); they are not pass/fail limits and do not change the findings above.**

| Key | Default | Note |
|---|---|---|
| `ex_plan_good_pct` | 90.0 | sustained speed vs subscribed plan |
| `ex_plan_acceptable_pct` | 70.0 |  |
| `ex_inet_rtt_good` | 30.0 | idle RTT to a nearby Internet server |
| `ex_gw_rtt_good` | 5.0 | idle RTT to the router over Wi-Fi |
| `ex_jitter_good` | 5.0 |  |
| `ex_loss_good` | 0.5 |  |
| `ex_dns_uncached_good` | 50.0 |  |
| `ex_dns_cached_good` | 20.0 |  |
| `ex_dns_cached_acceptable` | 50.0 |  |
| `ex_cca_good` | 30.0 |  |
| `ex_cca_acceptable` | 60.0 |  |
| `ex_tcp_retx_good` | 1.0 |  |
