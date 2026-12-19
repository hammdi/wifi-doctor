"""Markdown diagnostic report. Facts, estimates, unavailable metrics and hypotheses
are kept in separate sections. No MAC addresses or BSSIDs are ever included."""

from __future__ import annotations

from ..analysis.engine import bottlenecks, ranked_bottlenecks
from ..core.models import Evidence, Issue, Measurement, RunResult, Severity, Status
from ..optimization.compare import Comparison

SEV_ICON = {Severity.CRITICAL: "🔴 CRITICAL", Severity.HIGH: "🟠 HIGH", Severity.MEDIUM: "🟡 MEDIUM",
            Severity.LOW: "🔵 LOW", Severity.INFO: "⚪ INFO"}

MODULE_TITLES = {
    "interface": "Network interface", "wifi": "Wi-Fi link & environment", "gateway": "Gateway (router)",
    "latency": "Internet latency / jitter / loss", "dns": "DNS", "traceroute": "Path (traceroute)",
    "devices": "Local devices", "speed": "Throughput & latency under load", "wifi_privileged": "wdutil (privileged)",
}


_WHOLE_UNITS = {"networks", "network", "entries", "entry", "devices", "device", "hops", "hop", "errors", "error",
                "types", "type", "", "dBm", "Mbps", "RPM"}


def fmt(value, unit: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, float) and value.is_integer() and unit in _WHOLE_UNITS:
        s = f"{value:.0f}"
    elif isinstance(value, float):
        s = f"{value:.0f}" if abs(value) >= 100 else f"{value:.1f}" if abs(value) >= 10 else f"{value:.2f}"
    else:
        s = str(value)
    return f"{s} {unit}".strip()


def _ev(e: Evidence) -> str:
    tag = "" if e.status == Status.MEASURED else f" _({e.status})_"
    return f"- {e.description}: **{fmt(e.value, e.unit)}**{tag}"


def _label(m: Measurement) -> str:
    return f"{m.metric} [{m.target}]" if m.target else m.metric


def _table(ms: list[Measurement], with_reason: bool = False) -> list[str]:
    if with_reason:
        rows = ["| Metric | Reason | Source |", "|---|---|---|"]
        rows += [f"| {_label(m)} | {m.detail} | {m.source} |" for m in ms]
        return rows
    rows = ["| Metric | Value | n | Source | Notes |", "|---|---|---|---|---|"]
    for m in ms:
        rows.append(f"| {_label(m)} | {fmt(m.value, m.unit)} | {m.n if m.n is not None else ''} | {m.source} | "
                    f"{m.detail} |")
    return rows


def _issue(i: Issue, n: int) -> list[str]:
    out = [f"### {n}. {i.title}", "",
           f"**Severity:** {SEV_ICON[i.severity]} · **Dimension:** {i.dimension} · "
           f"**Confidence in cause:** {i.confidence}", "",
           "**Evidence (measured / estimated facts):**", *[_ev(e) for e in i.evidence], "",
           f"**Probable cause (hypothesis):** {i.probable_cause}", "",
           f"**Recommended action:** {i.recommendation}", "",
           f"**Expected benefit:** {i.expected_benefit}", ""]
    if i.verify_with:
        out += [f"**How to verify:** {i.verify_with}", ""]
    return out


def _dimension_summary(run: RunResult) -> list[str]:
    rows = ["| Area | Assessment | Severity | Confidence |", "|---|---|---|---|"]
    for dim, issue in bottlenecks(run.issues).items():
        if issue is None:
            rows.append(f"| {dim} | No problem detected by the measurements | — | — |")
        else:
            rows.append(f"| {dim} | {issue.title} | {SEV_ICON[issue.severity]} | {issue.confidence} |")
    return rows


def _key_numbers(run: RunResult) -> list[str]:
    def v(mod, metric, target=None):
        m = run.module(mod).get(metric, target) if run.module(mod) else None
        return m if m and m.available else None

    picks = [
        ("Download (median)", v("speed", "download_mbps")), ("Upload (median)", v("speed", "upload_mbps")),
        ("Idle RTT to Internet", v("speed", "idle_rtt_ms", "internet")),
        ("RTT during download", v("speed", "loaded_dl_rtt_ms", "internet")),
        ("RTT during upload", v("speed", "loaded_ul_rtt_ms", "internet")),
        ("Bufferbloat grade", v("speed", "bufferbloat_grade")),
        ("Gateway RTT (median)", v("gateway", "rtt_median_ms", "gateway")),
        ("Gateway jitter", v("gateway", "jitter_ms", "gateway")),
        ("Gateway loss", v("gateway", "loss_pct", "gateway")),
        ("Wi-Fi RSSI / SNR", None), ("Wi-Fi PHY rate", v("wifi", "tx_rate_mbps")),
    ]
    rows = ["| Metric | Value | Status |", "|---|---|---|"]
    for name, m in picks:
        if name == "Wi-Fi RSSI / SNR":
            r, s = v("wifi", "rssi_dbm"), v("wifi", "snr_db")
            if r:
                rows.append(f"| {name} | {fmt(r.value, 'dBm')} / {fmt(s.value if s else None, 'dB')} | measured |")
            continue
        if m:
            rows.append(f"| {name} | {fmt(m.value, m.unit)} | {m.status} |")
    return rows


CONSISTENCY_METRICS = [
    ("Download, Apple CDN (networkQuality)", "speed", "download_mbps", ""),
    ("Download, Cloudflare (1 stream)", "speed", "cf_single_stream_mbps", ""),
    ("Upload (networkQuality)", "speed", "upload_mbps", ""),
    ("Idle RTT to 1.1.1.1", "latency", "rtt_median_ms", "1.1.1.1"),
    ("Jitter to 1.1.1.1", "latency", "jitter_ms", "1.1.1.1"),
    ("Network-queue increase, download", "speed", "network_increase_dl_ms", ""),
    ("Network-queue increase, upload", "speed", "network_increase_ul_ms", ""),
    ("ICMP loss to Internet during download", "speed", "loaded_dl_loss_pct", "internet"),
    ("ICMP loss to Internet during upload", "speed", "loaded_ul_loss_pct", "internet"),
    ("ICMP loss to router during load (ul)", "speed", "loaded_ul_loss_pct", "gateway"),
    ("Responsiveness download (RPM)", "speed", "dl_responsiveness_rpm", ""),
    ("Responsiveness upload (RPM)", "speed", "ul_responsiveness_rpm", ""),
    ("Gateway RTT", "gateway", "rtt_median_ms", "gateway"),
    ("Gateway jitter", "gateway", "jitter_ms", "gateway"),
    ("Wi-Fi RSSI", "wifi", "rssi_dbm", ""),
    ("Overlapping networks (cached scan, estimate)", "wifi", "overlapping_networks", ""),
    ("DNS uncached, system resolver", "dns", "dns_uncached_median_ms", "@system"),
]


def render_consistency(runs: list[RunResult]) -> str:
    """Per-run values of key metrics, to show whether conclusions hold across repeated runs."""
    from ..core import stats as st
    if len(runs) < 2:
        return ""
    head = "| Metric | " + " | ".join(f"run #{r.run_id}" for r in runs) + " | median | range |"
    L = ["## Consistency across repeated runs", "",
         f"Each column is an independent full diagnostic ({len(runs)} runs, label `{runs[0].label}`). "
         "A conclusion is only drawn when it holds across runs.", "", head,
         "|---|" + "---|" * (len(runs) + 2)]
    for name, mod, metric, target in CONSISTENCY_METRICS:
        vals, unit = [], ""
        for r in runs:
            t = (r.context.dns_servers[0] if r.context.dns_servers else "") if target == "@system" else target
            m = r.module(mod).get(metric, t) if r.module(mod) else None
            ok = m is not None and m.available and m.numeric is not None
            vals.append(m.numeric if ok else None)
            unit = unit or (m.unit if m else "")
        known = [x for x in vals if x is not None]
        if not known:
            continue
        L.append(f"| {name} | " + " | ".join(fmt(x, unit) for x in vals) +
                 f" | **{fmt(st.median(known), unit)}** | {fmt(min(known))}–{fmt(max(known), unit)} |")
    return "\n".join(L + [""])


def render_report(run: RunResult, comparisons: list[Comparison] | None = None,
                  consistency: list[RunResult] | None = None, *, show_ssid: bool = False) -> str:
    """Markdown report. The network name is withheld unless ``show_ssid`` (reports are meant to be shareable)."""
    ctx = run.context
    ssid = (ctx.ssid if show_ssid else "hidden (use --show-ssid)") if ctx.ssid else "—"
    dur = (run.finished_at - run.started_at).total_seconds() if run.finished_at else None
    L: list[str] = [
        "# WiFi Doctor — Diagnostic Report", "",
        f"- **Run:** #{run.run_id} · label `{run.label}` · profile `{run.profile}`",
        f"- **Started:** {run.started_at.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}"
        + (f" · duration {dur:.0f} s" if dur else ""),
        f"- **macOS:** {ctx.os_version or '—'} · **interface:** {ctx.interface or '—'} "
        f"({'Wi-Fi' if ctx.is_wifi else 'not Wi-Fi'}) · **SSID:** {ssid}",
        f"- **Gateway:** {ctx.gateway or '—'} · **subnet:** {ctx.cidr or '—'} · "
        f"**DNS:** {', '.join(ctx.dns_servers) or '—'}",
        "- **Mode:** read-only. No router, DNS, interface, firewall or Wi-Fi setting was changed.", "",
        "## 1. Summary — most likely bottlenecks", "",
    ]
    ranked = ranked_bottlenecks(run.issues)
    if ranked:
        for n, i in enumerate(ranked[:6], 1):
            L.append(f"{n}. **{i.title}** — {SEV_ICON[i.severity]}, confidence {i.confidence}. "
                     f"_{i.probable_cause.split('. ')[0].rstrip('.')}._")
    else:
        L.append("No bottleneck detected by the current measurements.")
    L += ["", "### Assessment by area", "", *_dimension_summary(run), "", "### Key numbers", "", *_key_numbers(run), ""]
    if consistency:
        L += [render_consistency(consistency)]

    measured, estimated, unavailable = [], [], []
    for name, mod in run.modules.items():
        for m in mod.measurements:
            if m.metric == "module_status":
                continue
            (measured if m.status == Status.MEASURED else estimated if m.status == Status.ESTIMATED
             else unavailable).append((name, m))

    L += ["## 2. Measured facts", "", "Values obtained directly from repeated measurements. `n` = number of "
          "observations behind the value (medians are used for central tendency).", ""]
    for name in run.modules:
        ms = [m for mod_name, m in measured if mod_name == name]
        if ms:
            L += [f"### {MODULE_TITLES.get(name, name)}", "", *_table(ms), ""]
    L += ["## 3. Estimates and derived values", "", "Derived from measurements or from sources known to be imprecise "
          "(e.g. the macOS cached Wi-Fi scan). Treat as indicative.", ""]
    L += [*_table([m for _, m in estimated]), ""] if estimated else ["None.", ""]
    L += ["## 4. Unavailable metrics", ""]
    L += [*_table([m for _, m in unavailable], with_reason=True), ""] if unavailable else ["None.", ""]

    L += ["## 5. Detected issues (evidence → hypothesis → action)", ""]
    if run.issues:
        for n, i in enumerate(run.issues, 1):
            L += _issue(i, n)
    else:
        L += ["No issues detected.", ""]

    wifi = run.module("wifi")
    if wifi and wifi.facts.get("blocks_5g_80"):
        L += ["## 6. Channel environment (cached scan, indicative)", "",
              "| 5 GHz 80 MHz block | Networks seen | DFS |", "|---|---|---|"]
        for b, info in sorted(wifi.facts["blocks_5g_80"].items(), key=lambda kv: int(kv[0])):
            L.append(f"| {int(b)}–{int(b) + 12} | {info['networks']} | {'yes' if info['dfs'] else 'no'} |")
        occ = wifi.facts.get("channels_24_occupancy", {})
        if occ:
            L += ["", "| 2.4 GHz channel | Overlapping networks seen |", "|---|---|"]
            L += [f"| {int(c)} | {k} |" for c, k in sorted(occ.items(), key=lambda kv: int(kv[0]))]
        L.append("")

    devices = run.module("devices")
    if devices and devices.facts.get("devices"):
        L += ["## 7. Devices on the local network", "", "MAC addresses are not shown (stored only as salted hashes).",
              "", "| IP | Answers ping | In ARP cache | Private (randomized) MAC | Role |", "|---|---|---|---|---|"]
        for d in devices.facts["devices"]:
            role = "gateway" if d.get("is_gateway") else "this Mac" if d.get("is_self") else ""
            rnd = "—" if d.get("randomized_mac") is None else "yes" if d["randomized_mac"] else "no"
            L.append(f"| {d['ip']} | {'yes' if d['icmp'] else 'no'} | {'yes' if d['arp'] else 'no'} | {rnd} | {role} |")
        if devices.facts.get("bonjour_types"):
            L += ["", f"Bonjour service types advertised: {', '.join(devices.facts['bonjour_types'])}"]
        L.append("")

    if comparisons:
        L += ["## Before / after comparison", "", "| Metric | Baseline (median, n) | After (median, n) | Change | p | "
              "p (Holm) | Verdict |", "|---|---|---|---|---|---|---|"]
        for c in comparisons:
            L.append(f"| {c.label} | {fmt(c.baseline_median, c.unit)} ({c.baseline_n}) | "
                     f"{fmt(c.after_median, c.unit)} ({c.after_n}) | {fmt(c.change, c.unit)} | "
                     f"{fmt(c.p_value)} | {fmt(c.p_adjusted)} | {c.verdict} |")
        L.append("")

    notes = [(n, x) for n, mod in run.modules.items() for x in mod.notes]
    errors = [(n, x) for n, mod in run.modules.items() for x in mod.errors]
    L += ["## 8. Data-quality notes", ""]
    L += [f"- **{n}:** {x}" for n, x in notes] or ["None."]
    if errors:
        L += ["", "**Errors during collection:**", *[f"- **{n}:** {x}" for n, x in errors]]
    L += ["", "## 9. Methodology", "",
          "- Latency: ICMP echo, repeated samples per target; median, p95, sample stdev, jitter = mean absolute "
          "difference of consecutive RTTs; loss from sent/received counts.",
          "- Throughput: Apple `networkQuality` (multi-stream HTTP/2 to Apple CDN), download-only and upload-only "
          "runs repeated per round; optional single-stream Cloudflare download as a cross-check.",
          "- Bufferbloat: ICMP to the router and to an Internet target *during* each throughput run versus an "
          "idle baseline taken immediately before; the router-vs-Internet difference localises the queue.",
          "- DNS: `dig` against the system resolver and public references; cached = repeated popular names, "
          "uncached = random names under example.* (forces recursion).",
          "- Wi-Fi: repeated `system_profiler` snapshots (unprivileged). Neighbour list is a cached scan → estimates "
          "only. Airtime utilisation (CCA) requires the optional manual `sudo wdutil info` import.",
          "- Devices: `fping` ICMP sweep of the subnet + ARP cache + Bonjour browse (no nmap).",
          "- Classification thresholds: `wifi_doctor/analysis/thresholds.py`. Expected benefits are qualitative; "
          "only a before/after comparison (`wifi-doctor compare`) can quantify an improvement.", ""]
    return "\n".join(L)
