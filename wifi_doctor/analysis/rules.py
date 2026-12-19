"""Classification rules.

Each rule reads measurements from a RunResult and returns zero or more Issues.
Evidence lists only measured/estimated facts; the probable cause is always
phrased as a hypothesis with a confidence level. Expected benefits are qualitative:
the only way to quantify an improvement is a before/after experiment.

Texts come from the translation catalogue (``issue.<code>.<field>`` keys). The issue
stores the keys and parameters it used (``Issue.params``) and its texts in English, so
CLI/Markdown output stays English while the dashboard and PDF render any language.

M1 (2026-12-16): the old rule "download speed depends on the destination server" compared
the multi-stream Apple figure with a *short* single-stream Cloudflare transfer started after
idle. A short transfer can ride an ISP burst allowance, so it is not sustained throughput and
cannot show that one server path is slower. Short transfers are now only compared with
sustained throughput to flag a *possible* burst allowance (low confidence, informational);
server dependence would need sustained downloads from at least two servers, which the engine
does not measure, so it is reported as unavailable rather than inferred.
"""

from __future__ import annotations

from typing import Any, Callable

from ..core.models import Confidence, Dimension, Evidence, Issue, Measurement, RunResult, Severity
from ..i18n import t
from .thresholds import Thresholds

FIELDS = ("title", "cause", "action", "benefit", "verify")


class View:
    """Convenience accessor over a RunResult."""

    def __init__(self, run: RunResult):
        self.run = run

    def m(self, module: str, metric: str, target: str | None = None) -> Measurement | None:
        mod = self.run.module(module)
        if mod is None:
            return None
        m = mod.get(metric, target)
        return m if m is not None and m.available else None

    def v(self, module: str, metric: str, target: str | None = None) -> float | None:
        m = self.m(module, metric, target)
        return m.numeric if m else None

    def ev(self, desc: str, module: str, metric: str, target: str | None = None) -> Evidence | None:
        m = self.m(module, metric, target)
        return Evidence.of(desc, module, m) if m else None

    def facts(self, module: str) -> dict:
        mod = self.run.module(module)
        return mod.facts if mod else {}


def _evs(*items: Evidence | None) -> list[Evidence]:
    return [e for e in items if e is not None]


def evidence_text(e: Evidence, lang: str | None = None) -> str:
    """Language-independent label of a piece of evidence: the metric's name plus its target."""
    from ..i18n import has
    key = f"m.{e.module}.{e.metric}"
    if not has(key, "en"):
        return e.description
    label = t(key, lang)
    if e.target:
        tgt = t(f"target.{e.target}", lang) if e.target in ("gateway", "internet") else e.target
        label += f" ({tgt})"
    return label


def render_field(params: dict[str, Any], field: str, lang: str | None = None) -> str:
    """Text of one issue field in ``lang`` from the stored keys and parameters."""
    keys = params.get("_keys", {}).get(field)
    if not keys:
        return ""
    if isinstance(keys, str):
        keys = [keys]
    values = {k: v for k, v in params.items() if not k.startswith("_")}
    for k, v in list(values.items()):  # parameters ending in _t are translation keys themselves
        if k.endswith("_t") and isinstance(v, str):
            values[k[:-2]] = t(v, lang)
    return " ".join(t(k, lang, **values) for k in keys)


def make_issue(code: str, dimension: Dimension, severity: Severity, evidence: list[Evidence],
               confidence: Confidence, *, base: str | None = None, keys: dict[str, str | list[str]] | None = None,
               **params: Any) -> Issue:
    """Build an Issue whose texts come from ``issue.<base>.<field>`` (or ``keys`` overrides)."""
    base = base or code
    k: dict[str, str | list[str]] = {f: f"issue.{base}.{f}" for f in FIELDS}
    k.update(keys or {})
    p = {**params, "_keys": k}
    text = {f: render_field(p, f, "en") for f in FIELDS}
    return Issue(code, text["title"], dimension, severity, evidence, text["cause"], confidence, text["action"],
                 text["benefit"], text["verify"], p)


Rule = Callable[[View, Thresholds], list[Issue]]
DIRS = (("dl", "word.download"), ("ul", "word.upload"))


# --- Wi-Fi -----------------------------------------------------------------

def weak_signal(v: View, t_: Thresholds) -> list[Issue]:
    rssi, snr = v.v("wifi", "rssi_dbm"), v.v("wifi", "snr_db")
    if rssi is None:
        return []
    sev = Severity.INFO
    if rssi <= t_.rssi_weak or (snr is not None and snr < t_.snr_poor):
        sev = Severity.HIGH
    elif rssi <= t_.rssi_fair or (snr is not None and snr < t_.snr_fair):
        sev = Severity.MEDIUM
    out: list[Issue] = []
    if sev > Severity.INFO:
        out.append(make_issue(
            "wifi.weak_signal", Dimension.WIFI, sev,
            _evs(v.ev("Median RSSI", "wifi", "rssi_dbm"), v.ev("Median SNR", "wifi", "snr_db"),
                 v.ev("Median PHY rate", "wifi", "tx_rate_mbps")), Confidence.HIGH))
    sd = v.v("wifi", "rssi_stdev_db")
    if sd is not None and sd >= t_.rssi_stdev_unstable:
        out.append(make_issue(
            "wifi.unstable_signal", Dimension.WIFI, Severity.LOW,
            _evs(v.ev("RSSI standard deviation", "wifi", "rssi_stdev_db"), v.ev("Minimum RSSI", "wifi", "rssi_min_dbm")),
            Confidence.LOW))
    return out


def channel_overlap(v: View, t_: Thresholds) -> list[Issue]:
    ov = v.m("wifi", "overlapping_networks")
    band = v.m("wifi", "band")
    if ov is None or ov.numeric is None or band is None:
        return []
    n = int(ov.numeric)
    if n < t_.overlap_low:
        return []
    facts = v.facts("wifi")
    action_key, params = "issue.wifi.channel_overlap.action", {}
    if band.value == "5":
        blocks = facts.get("blocks_5g_80", {})
        if blocks:
            ranked = sorted(blocks.items(), key=lambda kv: (kv[1]["networks"], kv[1]["dfs"], int(kv[0])))
            params["blocks"] = "; ".join(f"{int(b)}–{int(b) + 12}: {info['networks']}{' (DFS)' if info['dfs'] else ''}"
                                         for b, info in ranked)
            action_key = "issue.wifi.channel_overlap.action_5g"
    else:
        occ = facts.get("channels_24_occupancy", {})
        if occ:
            params["occupancy"] = ", ".join(f"{c}: {k}" for c, k in sorted(occ.items(), key=lambda kv: int(kv[0])))
            action_key = "issue.wifi.channel_overlap.action_24g"
    gw_med, gw_jit = v.v("gateway", "rtt_median_ms", "gateway"), v.v("gateway", "jitter_ms", "gateway")
    gw_loss = v.v("gateway", "loss_pct", "gateway")
    no_effect = (gw_med is not None and gw_med < t_.gw_rtt_medium and gw_jit is not None and
                 gw_jit < t_.gw_jitter_medium and (gw_loss or 0) < t_.loss_medium)
    sev = Severity.MEDIUM if n >= t_.overlap_medium else Severity.LOW
    if no_effect:
        sev = Severity.LOW
    cause: list[str] = ["issue.wifi.channel_overlap.cause"]
    if no_effect:
        cause.append("issue.wifi.channel_overlap.cause_no_effect")
    return [make_issue(
        "wifi.channel_overlap", Dimension.WIFI, sev,
        _evs(Evidence.of("Overlapping networks (cached scan)", "wifi", ov), v.ev("Current channel", "wifi", "channel"),
             v.ev("Channel width", "wifi", "channel_width_mhz"),
             v.ev("Gateway median RTT", "gateway", "rtt_median_ms", "gateway"),
             v.ev("Gateway jitter", "gateway", "jitter_ms", "gateway")),
        Confidence.LOW, keys={"cause": cause, "action": action_key}, **params)]


def band_choice(v: View, t_: Thresholds) -> list[Issue]:
    band = v.m("wifi", "band")
    if band is None or band.value != "2.4":
        return []
    return [make_issue(
        "wifi.band_24", Dimension.WIFI, Severity.MEDIUM,
        _evs(Evidence.of("Current band", "wifi", band), v.ev("Networks seen on 5 GHz", "wifi", "neighbours_5ghz")),
        Confidence.MEDIUM)]


def wifi_throughput_limit(v: View, t_: Thresholds) -> list[Issue]:
    phy, dl = v.v("wifi", "tx_rate_mbps"), v.v("speed", "download_mbps")  # sustained only
    if phy is None or dl is None:
        return []
    if dl >= phy * t_.phy_efficiency:
        return [make_issue(
            "wifi.link_limits_throughput", Dimension.THROUGHPUT, Severity.MEDIUM,
            _evs(v.ev("Median download (sustained)", "speed", "download_mbps"),
                 v.ev("Median PHY rate", "wifi", "tx_rate_mbps")),
            Confidence.MEDIUM, efficiency=f"{t_.phy_efficiency:.0%}")]
    return []


# --- Local segment / router ---------------------------------------------------

def gateway_quality(v: View, t_: Thresholds) -> list[Issue]:
    med, jit = v.v("gateway", "rtt_median_ms", "gateway"), v.v("gateway", "jitter_ms", "gateway")
    spk, loss = v.v("gateway", "spike_pct", "gateway"), v.v("gateway", "loss_pct", "gateway")
    rssi = v.v("wifi", "rssi_dbm")
    if med is None:
        return []
    out: list[Issue] = []
    good_signal = rssi is not None and rssi > t_.rssi_fair
    sev = Severity.INFO
    if med >= t_.gw_rtt_high:
        sev = Severity.HIGH
    elif med >= t_.gw_rtt_medium or (jit is not None and jit >= t_.gw_jitter_medium) or \
            (spk is not None and spk >= t_.gw_spike_pct_medium):
        sev = Severity.MEDIUM
    if sev > Severity.INFO:
        out.append(make_issue(
            "local.gateway_latency", Dimension.LATENCY, sev,
            _evs(v.ev("Gateway median RTT", "gateway", "rtt_median_ms", "gateway"),
                 v.ev("Gateway jitter", "gateway", "jitter_ms", "gateway"),
                 v.ev("Gateway latency spikes", "gateway", "spike_pct", "gateway"),
                 v.ev("Gateway p95 RTT", "gateway", "rtt_p95_ms", "gateway"), v.ev("Median RSSI", "wifi", "rssi_dbm")),
            Confidence.MEDIUM if good_signal else Confidence.LOW,
            keys={"cause": ["issue.local.gateway_latency.cause_good_signal" if good_signal else
                            "issue.local.gateway_latency.cause_weak_signal",
                            "issue.local.gateway_latency.cause_icmp_note"]}))
    if loss is not None and loss >= t_.loss_medium:
        out.append(make_issue(
            "local.gateway_loss", Dimension.WIFI, Severity.HIGH if loss >= t_.loss_high else Severity.MEDIUM,
            _evs(v.ev("Gateway packet loss", "gateway", "loss_pct", "gateway"), v.ev("Median RSSI", "wifi", "rssi_dbm"),
                 v.ev("Median SNR", "wifi", "snr_db")),
            Confidence.MEDIUM))
    return out


def interface_errors(v: View, t_: Thresholds) -> list[Issue]:
    d = v.v("interface", "errors_during_window")
    if not d:
        return []
    return [make_issue("local.interface_errors", Dimension.WIFI, Severity.MEDIUM,
                       _evs(v.ev("Errors during idle window", "interface", "errors_during_window"),
                            v.ev("Input errors total", "interface", "in_errors_total")), Confidence.MEDIUM)]


def local_traffic(v: View, t_: Thresholds) -> list[Issue]:
    rx, tx = v.v("interface", "idle_rx_kbps"), v.v("interface", "idle_tx_kbps")
    if rx is None or tx is None or max(rx, tx) < t_.idle_traffic_kbps:
        return []
    return [make_issue("measurement.background_traffic", Dimension.MEASUREMENT, Severity.LOW,
                       _evs(v.ev("Idle receive rate", "interface", "idle_rx_kbps"),
                            v.ev("Idle transmit rate", "interface", "idle_tx_kbps")), Confidence.HIGH)]


# --- Internet path -----------------------------------------------------------

def _tcp_corroborates(v: View, t_: Thresholds) -> Evidence | None:
    """TCP-level evidence that loss also hits application traffic (needs counters macOS hides by default)."""
    m = v.m("interface", "tcp_retransmit_pct")
    if m is not None and m.numeric is not None and m.numeric >= t_.tcp_retransmit_medium:
        return Evidence.of("TCP retransmissions", "interface", m)
    return None


def internet_loss(v: View, t_: Thresholds) -> list[Issue]:
    mod = v.run.module("latency")
    if mod is None:
        return []
    lossy = [m for m in mod.measurements if m.metric == "loss_pct" and m.available and m.numeric is not None
             and m.numeric >= t_.loss_medium]
    gw_loss = v.v("gateway", "loss_pct", "gateway") or 0.0
    if len(lossy) < 2 or gw_loss >= t_.loss_medium:
        return []
    worst = max(m.numeric for m in lossy if m.numeric is not None)
    tcp = _tcp_corroborates(v, t_)
    # ICMP-only loss stays low-confidence: routers may rate-limit or deprioritise ping.
    return [make_issue(
        "internet.packet_loss", Dimension.LATENCY, Severity.HIGH if worst >= t_.loss_high else Severity.MEDIUM,
        [Evidence.of(f"Loss to {m.target}", "latency", m) for m in lossy] +
        _evs(v.ev("Gateway loss (local segment)", "gateway", "loss_pct", "gateway"), tcp),
        Confidence.MEDIUM if tcp else Confidence.LOW,
        keys={"cause": ["issue.internet.packet_loss.cause",
                        "issue.common.tcp_corroborated" if tcp else "issue.common.icmp_only"]})]


def internet_latency(v: View, t_: Thresholds) -> list[Issue]:
    mod = v.run.module("latency")
    if mod is None:
        return []
    out: list[Issue] = []
    rtts = [m for m in mod.measurements if m.metric == "rtt_median_ms" and m.available and m.numeric is not None]
    jits = [m for m in mod.measurements if m.metric == "jitter_ms" and m.available and m.numeric is not None]
    best = min(rtts, key=lambda m: m.numeric or 0.0, default=None)
    if best is not None and best.numeric is not None and best.numeric >= t_.inet_rtt_medium:
        out.append(make_issue(
            "internet.high_latency", Dimension.LATENCY,
            Severity.HIGH if best.numeric >= t_.inet_rtt_high else Severity.MEDIUM,
            [Evidence.of(f"Median RTT to {m.target}", "latency", m) for m in rtts] +
            _evs(v.ev("Gateway median RTT", "gateway", "rtt_median_ms", "gateway")), Confidence.MEDIUM))
    noisy = [m for m in jits if m.numeric is not None and m.numeric >= t_.inet_jitter_medium]
    gw_jit = v.v("gateway", "jitter_ms", "gateway")
    if len(noisy) >= 2:
        local = gw_jit is not None and gw_jit >= t_.gw_jitter_medium
        out.append(make_issue(
            "internet.unstable", Dimension.LATENCY,
            Severity.HIGH if max(m.numeric for m in noisy if m.numeric is not None) >= t_.inet_jitter_high
            else Severity.MEDIUM,
            [Evidence.of(f"Jitter to {m.target}", "latency", m) for m in noisy] +
            _evs(v.ev("Gateway jitter", "gateway", "jitter_ms", "gateway")), Confidence.MEDIUM,
            keys={"cause": "issue.internet.unstable.cause_local" if local else "issue.internet.unstable.cause_wan"}))
    return out


def _network_increase(v: View, key: str) -> Measurement | None:
    """Network-queue latency increase under load (falls back to ICMP-only)."""
    return v.m("speed", f"network_increase_{key}_ms") or v.m("speed", f"latency_increase_{key}_ms", "internet")


def bufferbloat(v: View, t_: Thresholds) -> list[Issue]:
    out: list[Issue] = []
    for key, word in DIRS:
        inet = _network_increase(v, key)
        if inet is None or inet.numeric is None or inet.numeric < t_.bloat_low:
            continue
        inc = inet.numeric
        gw = v.v("speed", f"latency_increase_{key}_ms", "gateway")
        sev = (Severity.CRITICAL if inc >= t_.bloat_critical else Severity.HIGH if inc >= t_.bloat_high
               else Severity.MEDIUM if inc >= t_.bloat_medium else Severity.LOW)
        local = gw is not None and gw >= max(t_.bloat_low, t_.lan_share_of_bloat * inc)
        out.append(make_issue(
            f"load.bufferbloat_{key}", Dimension.LATENCY_UNDER_LOAD, sev,
            _evs(v.ev("Idle median RTT to Internet", "speed", "idle_rtt_ms", "internet"),
                 v.ev("Median RTT to Internet under load", "speed", f"loaded_{key}_rtt_ms", "internet"),
                 Evidence.of("Network-queue latency increase", "speed", inet),
                 v.ev("ICMP latency increase (Internet)", "speed", f"latency_increase_{key}_ms", "internet"),
                 v.ev("New-connection handshake increase", "speed", f"new_conn_increase_{key}_ms"),
                 v.ev("Median latency increase (router)", "speed", f"latency_increase_{key}_ms", "gateway"),
                 v.ev("networkQuality responsiveness", "speed", f"{key}_responsiveness_rpm"),
                 v.ev("networkQuality latency on loaded connections", "speed", f"nq_loaded_{key}_rtt_ms"),
                 v.ev("Bufferbloat grade", "speed", "bufferbloat_grade")),
            Confidence.MEDIUM if local else Confidence.HIGH, base="load.bufferbloat",
            keys={"cause": f"issue.load.bufferbloat.cause_{'local' if local else 'wan_' + key}"}, direction_t=word))
    return out


def inflow_latency(v: View, t_: Thresholds) -> list[Issue]:
    """networkQuality RPM low, but the network itself barely queues: explain the discrepancy."""
    out: list[Issue] = []
    for key, word in DIRS:
        rpm = v.m("speed", f"{key}_responsiveness_rpm")
        net = _network_increase(v, key)
        base = v.v("speed", "base_rtt_ms")
        if rpm is None or rpm.numeric in (None, 0) or net is None or net.numeric is None or base is None:
            continue
        rpm_extra = 60000.0 / rpm.numeric - base
        if rpm_extra < t_.bloat_high or net.numeric >= t_.bloat_low:
            continue
        out.append(make_issue(
            f"load.inflow_latency_{key}", Dimension.LATENCY_UNDER_LOAD, Severity.INFO,
            _evs(Evidence.of("networkQuality responsiveness", "speed", rpm),
                 v.ev("networkQuality idle base RTT", "speed", "base_rtt_ms"),
                 v.ev("In-flow latency on the loaded connections", "speed", f"nq_loaded_{key}_rtt_ms"),
                 v.ev("New-connection handshake increase", "speed", f"new_conn_increase_{key}_ms"),
                 v.ev("ICMP latency increase to Internet", "speed", f"latency_increase_{key}_ms", "internet"),
                 v.ev("ICMP latency increase to router", "speed", f"latency_increase_{key}_ms", "gateway")),
            Confidence.MEDIUM, base="load.inflow_latency", direction_t=word))
    return out


def loss_under_load(v: View, t_: Thresholds) -> list[Issue]:
    out: list[Issue] = []
    tcp = _tcp_corroborates(v, t_)
    for key, word in DIRS:
        inet = v.m("speed", f"loaded_{key}_loss_pct", "internet")
        gw = v.v("speed", f"loaded_{key}_loss_pct", "gateway")
        idle_loss = v.v("latency", "loss_pct", "1.1.1.1")
        if inet is None or inet.numeric is None or inet.numeric < t_.loss_high:
            continue
        if gw is not None and gw >= t_.loss_medium:
            continue  # local loss: covered by Wi-Fi/gateway rules
        if idle_loss is not None and idle_loss >= t_.loss_medium:
            continue  # lossy even when idle: covered by internet_loss
        out.append(make_issue(
            f"load.loss_{key}", Dimension.LATENCY_UNDER_LOAD, Severity.MEDIUM,
            _evs(Evidence.of("ICMP loss to Internet target under load", "speed", inet),
                 v.ev("ICMP loss to router under load", "speed", f"loaded_{key}_loss_pct", "gateway"),
                 v.ev("ICMP loss to the same target when idle", "latency", "loss_pct", "1.1.1.1"),
                 v.ev("ICMP latency increase to Internet", "speed", f"latency_increase_{key}_ms", "internet"), tcp),
            # ICMP-only: low confidence unless TCP-level evidence corroborates it.
            Confidence.MEDIUM if tcp else Confidence.LOW, base="load.loss",
            keys={"cause": ["issue.load.loss.cause",
                            "issue.common.tcp_corroborated" if tcp else "issue.common.icmp_only"]},
            direction_t=word))
    return out


def throughput_ceiling(v: View, t_: Thresholds) -> list[Issue]:
    """Sustained throughput vs the Wi-Fi link; short transfers are never used as sustained speed."""
    dl, phy = v.m("speed", "download_mbps"), v.v("wifi", "tx_rate_mbps")
    cv = v.v("speed", "download_cv_pct")
    ul = v.m("speed", "upload_mbps")
    cf = v.m("speed", "cf_single_stream_mbps")
    out: list[Issue] = []
    if dl is not None and dl.numeric is not None and phy is not None and dl.numeric < phy * t_.phy_efficiency:
        plateau = cv is not None and cv <= t_.plateau_cv_pct
        out.append(make_issue(
            "isp.throughput_ceiling", Dimension.THROUGHPUT, Severity.INFO,
            _evs(Evidence.of("Median download (sustained)", "speed", dl),
                 Evidence.of("Median upload (sustained)", "speed", ul) if ul else None,
                 v.ev("Median Wi-Fi PHY rate", "wifi", "tx_rate_mbps"),
                 v.ev("Download run-to-run variation", "speed", "download_cv_pct")),
            Confidence.MEDIUM if plateau else Confidence.LOW,
            keys={"cause": ["issue.isp.throughput_ceiling.cause",
                            "issue.isp.throughput_ceiling.cause_plateau" if plateau else
                            "issue.isp.throughput_ceiling.cause_variable"]}))
    if dl is not None and dl.numeric is not None and dl.numeric > 0 and cf is not None and \
            cf.numeric is not None and cf.numeric >= dl.numeric * t_.short_transfer_ratio:
        out.append(make_issue(
            "isp.short_transfer_burst", Dimension.THROUGHPUT, Severity.INFO,
            _evs(Evidence.of("Short transfer (25 MB, 1 stream, after idle)", "speed", cf),
                 Evidence.of("Median download (sustained)", "speed", dl)),
            Confidence.LOW, ratio=f"{cf.numeric / dl.numeric:.1f}"))
    if cv is not None and cv >= t_.noisy_cv_pct:
        out.append(make_issue(
            "measurement.throughput_variable", Dimension.MEASUREMENT, Severity.LOW,
            _evs(v.ev("Download variation", "speed", "download_cv_pct"),
                 v.ev("Upload variation", "speed", "upload_cv_pct")), Confidence.LOW))
    return out


def traceroute_path(v: View, t_: Thresholds) -> list[Issue]:
    mod = v.run.module("traceroute")
    if mod is None:
        return []
    big = [m for m in mod.measurements if m.metric == "largest_persistent_increase_ms" and m.available
           and m.numeric is not None and m.numeric >= t_.path_step_ms]
    if not big:
        return []
    return [make_issue("internet.path_latency", Dimension.LATENCY, Severity.LOW,
                       [Evidence.of(f"Persistent increase towards {m.target}", "traceroute", m) for m in big],
                       Confidence.LOW)]


# --- DNS -----------------------------------------------------------------

def dns_quality(v: View, t_: Thresholds) -> list[Issue]:
    mod = v.run.module("dns")
    if mod is None:
        return []
    system = v.facts("dns").get("system_resolvers", [])
    resolvers = v.facts("dns").get("resolvers", [])
    out: list[Issue] = []
    gw = v.v("gateway", "rtt_median_ms", "gateway")
    public = [r for r in resolvers if r not in system]
    best_pub = min((x for x in (v.v("dns", "dns_cached_median_ms", r) for r in public) if x is not None), default=None)
    for s in system:
        fail, cached = v.v("dns", "dns_failure_pct", s), v.v("dns", "dns_cached_median_ms", s)
        unc = v.v("dns", "dns_uncached_median_ms", s)
        base = _evs(v.ev(f"Failure rate @{s}", "dns", "dns_failure_pct", s),
                    v.ev(f"Cached median @{s}", "dns", "dns_cached_median_ms", s),
                    v.ev(f"Uncached median @{s}", "dns", "dns_uncached_median_ms", s))
        if fail is not None and fail >= t_.dns_fail_medium:
            out.append(make_issue("dns.failures", Dimension.DNS,
                                  Severity.HIGH if fail >= t_.dns_fail_high else Severity.MEDIUM, base,
                                  Confidence.MEDIUM, server=s))
        if unc is not None and unc >= t_.dns_uncached_medium:
            out.append(make_issue("dns.slow_recursion", Dimension.DNS, Severity.MEDIUM, base, Confidence.MEDIUM,
                                  server=s))
        if cached is not None and gw is not None and best_pub is not None and \
                cached - gw >= t_.dns_proxy_overhead_low and cached > best_pub + 5:
            out.append(make_issue(
                "dns.proxy_overhead", Dimension.DNS, Severity.LOW,
                base + _evs(v.ev("Gateway median RTT", "gateway", "rtt_median_ms", "gateway")) +
                [Evidence.of(f"Cached median @{r}", "dns", m) for r in public
                 if (m := v.m("dns", "dns_cached_median_ms", r)) is not None],
                Confidence.MEDIUM, server=s))
        pub_unc = {r: x for r in public if (x := v.v("dns", "dns_uncached_median_ms", r)) is not None}
        if unc is not None and pub_unc and unc < t_.dns_uncached_medium:
            fastest = min(pub_unc, key=lambda r: pub_unc[r])
            if unc - pub_unc[fastest] >= t_.dns_upstream_gap:
                out.append(make_issue(
                    "dns.slower_upstream", Dimension.DNS, Severity.LOW,
                    base + [Evidence.of(f"Uncached median @{r}", "dns", m) for r in public
                            if (m := v.m("dns", "dns_uncached_median_ms", r)) is not None],
                    Confidence.MEDIUM, server=s, fastest=fastest))
    return out


ALL_RULES: list[Rule] = [weak_signal, channel_overlap, band_choice, wifi_throughput_limit, gateway_quality,
                         interface_errors, local_traffic, internet_loss, internet_latency, bufferbloat,
                         inflow_latency, loss_under_load, throughput_ceiling, traceroute_path, dns_quality]

# Codes produced by older versions that the current rules no longer emit. Stored runs that still
# carry one are re-analysed (`wifi-doctor reanalyze --all`); until then they are shown as retired.
RETIRED = {"isp.path_dependent_throughput": "isp.short_transfer_burst"}
