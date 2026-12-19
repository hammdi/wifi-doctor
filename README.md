# WiFi Doctor

Local, **read-only** macOS tool that measures Wi-Fi and Internet quality with repeated
samples, stores timestamped results in SQLite, classifies problems (evidence → hypothesis
→ action) and compares baseline vs post-change measurements. A local Streamlit dashboard (dark and light
themes; French, English and Arabic) shows everything and exports printable analytical PDF reports; a CLI does the
same from the terminal. Version 0.3.0 (macOS).

- Python 3 (tested on 3.14.6), macOS 15 (Apple Silicon). No Docker, no cloud services, no paid APIs, no nmap.
- Uses only built-in macOS tools: `networkQuality`, `ping`, `fping`, `dig`, `traceroute`,
  `system_profiler`, `netstat`, `arp`, `dns-sd`, `route`, `scutil`, `ipconfig`, `curl`.

## Safety and privacy guarantees (v1)

| Guarantee | How it is enforced |
|---|---|
| Never changes router, DNS, interfaces, firewall or Wi-Fi | Every command passes through `core/runner.py`: an allowlist of read-only tools plus argument checks that reject mutating sub-commands (`route add`, `arp -d`, `scutil --set`, `dns-sd -R`, HTTP POST…). `fping` may only target private/link-local ranges of /22 or smaller, so no external network can be swept. There is no shell, no `networksetup`, no `sudo`. Covered by tests. |
| Never asks for or stores a password | The optional privileged diagnostic is a **manual import**: you run `sudo wdutil info` yourself. |
| No MAC addresses / BSSIDs in logs, reports or DB | Salted SHA-256 hashes only (`data/.salt`, mode 600). The log filter redacts MACs and the SSID. |
| Network name not shared by accident | The SSID is stored only in the local DB. Reports and the dashboard hide it unless you ask (`--show-ssid`, sidebar toggle). |
| Facts vs hypotheses | Every value is `measured`, `estimated` or `unavailable` (with a reason). Issues separate evidence from the probable cause and its confidence. |
| No invented gains | Expected benefits are qualitative. An improvement is reported only by `compare` / the Experiments page: Mann-Whitney U test, Holm-adjusted p < 0.05 across all metrics compared, and a practical minimum change. |
| PDF reports stay private and local | Written to `reports/pdf/` only, never uploaded. No passwords, MACs or BSSIDs; SSID only with an explicit option; PDF metadata carries only the title, "WiFi Doctor" and the version (no user name, path or network name). Covered by tests. |
| Devices are never disconnected by the tool | "Forget" removes a device's **local history** only. Disconnecting a device is a manual router step; the Devices page explains it, with rollback. |
| Dashboard is read-only and local | Binds to `localhost` only, usage statistics off. Dashboard code contains no `subprocess`/`os.system`/`networksetup` (checked by a test); measurements go through the same Runner. The SSID is hidden unless you switch it on. |

## Install

```bash
cd "WiFi Doctor"
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"        # exact versions used: requirements-lock.txt
```

## Dashboard

```bash
.venv/bin/wifi-doctor dashboard                      # foreground; opens http://localhost:8501 — stop with Ctrl+C
.venv/bin/wifi-doctor dashboard --port 8600          # another port
.venv/bin/wifi-doctor dashboard --background         # detached; log in data/logs/dashboard.out
.venv/bin/wifi-doctor dashboard --stop               # stop the background instance (PID in data/dashboard.pid)
```

Equivalent without the wrapper: `.venv/bin/streamlit run wifi_doctor/dashboard/app.py --server.address localhost`.

**Language:** choose French (default), English or Arabic (right to left) in the sidebar. The choice is kept across
restarts and is also the default for PDFs and the assistant.

**After an update, restart the dashboard.** A running one keeps the old code in memory.

**Theme:** the **Dark mode** switch in the sidebar. The choice is saved in `data/preferences.json`, so it is
kept across pages and restarts. Every colour comes from one token set (`core/palette.py`, WCAG-checked in both
modes); charts, tables, cards and alerts follow it. PDFs are always printed on white.

| Page | What it shows |
|---|---|
| Overview | Health verdict; KPI cards with change vs previous run and sparklines; health-by-area donut; performance trend (download, upload, latency, DNS, signal; 7 days / 30 days / 1 year / all); more statistics (router RTT, jitter, loss, DNS, SNR, PHY rate, band/channel); prioritised **solutions** (who acts, risk, action, rollback, verification); findings with evidence; optional live ping check (not stored) |
| Speed analysis | Sustained speed (Apple, many parallel streams) against your plan; the short 25 MB transfer shown separately, never as your speed; per-round results, history, test conditions |
| Latency monitor | Router and Internet targets (median, p95, jitter, loss), ping sequence, idle vs loaded, ICMP loss vs TCP handshake evidence |
| Wi-Fi analyzer | SSID (hidden by default), band/channel/width, RSSI/noise/SNR, PHY rate; CCA congestion only from a manual `wdutil` import; unavailable metrics with reasons |
| Devices | Devices on your own subnet: online (answered ping, confirmed) vs ARP-cache-only (inferred); presence % and last-runs strip; status filter and search; device types; presence heat map; **rename** (local nickname), **forget** (removes local history, with confirmation), manual disconnect instructions with rollback; Bonjour services as inferred; count history |
| DNS analyzer | System resolver vs public resolvers, cached vs uncached, findings, history; never changes DNS |
| History | Any stored metric over time, date/label filters, compare two runs side by side |
| Experiments | Baseline vs after-change groups: significance, minimum meaningful change, clear "insufficient data" vs "no significant change"; save experiments |
| Optimization | **Guided plan** (9 ordered steps) and **full catalogue** (22 levers: radio, throughput, latency and gaming, DNS, devices) with what your measurements say, evidence, risk, cost, steps, rollback and verification |
| Assistant | Questions about your stored measurements, answered locally with cited facts; works without an AI model |
| Learn | Plain-language explanations of the terms |
| Settings | Language, assistant backend, router model and subscribed speeds |
| Reports | Generate a PDF (period by dates, label or runs; optional before/after comparison; SSID off by default) · report history with download and **regenerate** (old files kept) · track key figures over reports · compare two periods (same Holm-corrected test) · user-provided network facts (router model, connection type, plan) |

The sidebar can start a diagnostic (quick or full, any modules, a label) — the same engine and Runner as the CLI.
Design notes: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Use (CLI)

```bash
.venv/bin/wifi-doctor diagnose                       # full run (~5 min), label "baseline"
.venv/bin/wifi-doctor diagnose --quick               # ~1.5 min, fewer repetitions
.venv/bin/wifi-doctor diagnose --modules dns,gateway # any subset of modules
.venv/bin/wifi-doctor report --across baseline       # consolidated report over all "baseline" runs
.venv/bin/wifi-doctor history
.venv/bin/wifi-doctor modules
.venv/bin/wifi-doctor context
.venv/bin/wifi-doctor reanalyze --all                # re-apply the current rules to stored runs (no new measurements)
```

Reports are written to `reports/`. Data lives in `data/wifi_doctor.sqlite3` (override with `WIFI_DOCTOR_HOME`).

### PDF analytical reports

Built only from stored measurements; no new measurement is started.

```bash
.venv/bin/wifi-doctor pdf                                    # all stored runs
.venv/bin/wifi-doctor pdf --from 2026-12-16 --to 2026-12-20  # a date range (local dates, inclusive)
.venv/bin/wifi-doctor pdf --runs baseline --title "Baseline" # a label or run ids (1-3,5)
.venv/bin/wifi-doctor pdf --baseline baseline --after after-dns   # adds the before/after comparison
.venv/bin/wifi-doctor pdf --lang ar                          # fr, en or ar (default: dashboard language)
.venv/bin/wifi-doctor pdf --list                             # saved reports
.venv/bin/wifi-doctor pdf --regenerate 3                     # rebuild report #3 (new number, original kept)
```

Files go to `reports/pdf/WD-YYYY-NNNN.pdf` (override the folder with `WIFI_DOCTOR_REPORTS`). Contents: cover
(report ID, period, generation date), executive summary (health, confirmed vs suspected problems, unavailable
measurements), network environment, performance analysis (servers, latency/jitter/loss, DNS, idle vs loaded),
analytical charts, root-cause analysis by location (this Mac / Wi-Fi / router / ISP / external), prioritised
recommendations with risk and rollback, limitations and methodology, conclusion and roadmap. Every value is
labelled measured, estimated, unavailable or user-provided. The same stored data and settings always produce the
same content.

### Assistant

```bash
.venv/bin/wifi-doctor ask "Should I change my Wi-Fi channel?" --lang en   # fr, en or ar
.venv/bin/wifi-doctor ask "…" --backend deterministic --facts              # no AI model; also prints the cited facts
```

The built-in answers need no AI model. If [Ollama](https://ollama.com) is already running on this Mac,
`--backend auto` uses an installed model; nothing is ever downloaded, and no data leaves the Mac. The assistant cannot
run commands or change settings. Small local models can be imprecise: figures that are not in your measurements are
flagged, and the built-in answer is the reference.

### Before/after experiment (you make the change; the tool only measures)

```bash
wifi-doctor diagnose --label baseline      # run 3+ times, ideally at similar times of day
# ... you apply ONE change manually (e.g. a router setting) ...
wifi-doctor diagnose --label after-change  # run 3+ times
wifi-doctor compare --baseline baseline --after after-change --name "test" --change "what I changed"
```

Verdicts: `improved`, `worse`, `no significant change`, `below practical threshold`, `insufficient data`.
About 15 metrics are tested at once, so p-values are Holm-adjusted; otherwise two identical groups would show
roughly one chance "improved"/"worse". Each run counts as one value, so at least 3 runs per side are needed. With
3 against 3 the smallest possible p is 0.1: significance cannot be reached, and the result is only descriptive.
Use more runs per side for a firm verdict, above all when many metrics are compared.

### Optional privileged Wi-Fi data (manual)

```bash
.venv/bin/wifi-doctor wdutil-explain                     # what it adds (CCA airtime, NSS, MCS, BSSID hash…)
cd "WiFi Doctor"          # the project folder
sudo wdutil info | .venv/bin/wifi-doctor wdutil-import -
```

Your password goes to macOS in your own terminal; WiFi Doctor never sees it. This is the only source of channel use
(CCA): the public macOS Wi-Fi API does not offer it. Make at least 3 captures at different hours. You can also paste
the text or upload a file on the Wi-Fi page.

| Message | What to do |
|---|---|
| "usage text, not a measurement" | The command ran without `sudo`: add it |
| Password refused, or only the command was pasted | Run it again and paste the result, not the command |
| Wi-Fi off or not connected | Connect to Wi-Fi, then capture again |
| No CCA line | This macOS version or hardware does not show it; the value stays "unsupported" |

A failed import stores nothing. A successful one keeps a copy without identifiers in `data/wdutil-captures/`.

## Architecture

```
wifi_doctor/
  core/          models (Measurement/Status, ModuleResult, Issue, RunResult), read-only Runner,
                 stats (median, p95, jitter, loss, Mann-Whitney U), privacy, config/profiles,
                 palette.py (light/dark colour tokens), prefs.py (theme + user-provided facts)
  collectors/    pure parsers for each macOS tool (no I/O → unit-testable against fixtures)
  diagnostics/   independent modules: interface, wifi (+channels), gateway, latency, dns,
                 traceroute, devices, speed (+bufferbloat), privileged (wdutil import), context
  analysis/      thresholds + rules → Issues; ranking of most likely bottlenecks;
                 cca.py (channel use, one source for every page);
                 recommendations.py (playbook per issue: layer, who acts, risk, action, rollback)
  storage/       SQLite: runs, module_results, measurements, samples, issues, devices, device_labels,
                 experiments, reports
  optimization/  compare.py (baseline vs after) · plan.py (guided steps) · catalogue.py (22 levers)
  assistant/     built-in answers, facts with citations, optional local Ollama
  i18n/          translations (fr, en, ar) and technical phrases
  explain/       plain-language meaning of each value
  reporting/     Markdown report · analytics.py (report data model, no UI) · pdf.py + pdf_charts.py
                 (reportlab/matplotlib, always light) · service.py (generate, history, regenerate)
  engine.py      context → modules (heavy speed test last) → analysis
  cli.py         command-line interface
  dashboard/     Streamlit UI: data.py (read-only queries) · actions.py (run/import via engine) ·
                 ui.py / theme.py (components, palette) · views/ (one module per page) · app.py
tests/
  fixtures/      sanitized real outputs captured on this Mac + edge cases
  unit/          parsers, stats, safety guard, privacy, channels, each diagnostic, rules, storage, compare
  integration/   pipeline + CLI with a fake runner; `test_live.py` (real network, opt-in)
  dashboard/     Streamlit AppTest: every page empty/populated/partial, privacy, safety, CLI compatibility
```

Each diagnostic implements `run(ctx, runner, profile) -> ModuleResult` and is tested on its own with a `FakeRunner`. The fake runner also enforces the read-only allowlist.

## Measurement design (summary)

- **Repeated samples:** 100–150 pings per target, 6 Wi-Fi snapshots, DNS in several rounds,
  3 speed rounds (each round runs download and upload separately).
- **Latency under load:** ICMP to the router and to 1.1.1.1 *during* each networkQuality run,
  plus networkQuality's own handshake time for new connections. Together these give the
  network-queue increase. networkQuality's RPM also includes in-flow (endpoint buffer) latency,
  and the report keeps the two apart.
- **Short transfer:** one 25 MB Cloudflare download after an idle moment. It measures a start-up burst, not sustained
  speed, and does not show that one server is faster (correction M1).

## Testing

```bash
.venv/bin/pytest                    # 399 offline tests (no network)
.venv/bin/pytest tests/dashboard    # the 122 dashboard, language, theme, device and PDF tests
.venv/bin/pytest -m live            # 4 tests against the real Mac/network
```

Full results and coverage: [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

Test scenarios covered: healthy network; weak signal; gateway loss/latency; Internet-only loss
(needs ≥2 targets); bufferbloat located on the WAN side vs the LAN side; low RPM without network
queueing; loss under load; throughput limited by the plan vs by the network path vs by the Wi-Fi link; DNS
failures/slow recursion/proxy overhead/slower upstream; cached-scan name/band mismatch; silent
traceroute hops; ping DUP/late replies/SIGINT; networkQuality failure; a module crash that
doesn't abort the run; forbidden commands; redaction of logs, DB and reports; comparison with
too few samples, overlapping distributions, practical thresholds and A/A comparisons (multiple-testing
correction); dashboard pages with an empty database, missing modules and no Wi-Fi permission.

## Known limitations

- Without Location Services, macOS gives no live Wi-Fi scan and no BSSIDs. The neighbour list is a
  cached, sometimes inconsistent scan, so it is reported as an estimate.
- Unprivileged processes see TCP retransmit counters as zero, so they're marked unavailable.
- No upload cross-check: it would require sending data (HTTP POST), which the v1 guard forbids.
- ICMP can be treated differently from TCP/UDP by routers. Rules that rely only on ICMP use lower confidence.
- Channel use (CCA) needs a manual `sudo wdutil info` capture, and at least 3 captures before a channel change is suggested.
- The Markdown reports, CLI help and `wdutil-explain` are in English only.
- The dashboard has no authentication: it binds to localhost only and should not be exposed on the network.
- WiFi Doctor cannot disconnect or block devices (that would change the router). "Forget" only clears local history.
- The theme switch applies Streamlit's theme at runtime; it is one setting for the local app, not per browser tab.
- Report "Track over time" differences are descriptive; only "Compare periods" / Experiments test significance.

## Recovery

`data/` and `reports/` hold your own measurements. Git ignores them, so back up `data/` yourself.
Stop the dashboard before restoring the database; keep the current file until you have checked the result.

```bash
cd "WiFi Doctor"          # the project folder
mv data/wifi_doctor.sqlite3 data/wifi_doctor.replaced.sqlite3
cp data/backups/YOUR-BACKUP.sqlite3 data/wifi_doctor.sqlite3
.venv/bin/wifi-doctor history
```

To rebuild the Python environment: `python3 -m venv .venv`, then `.venv/bin/pip install -r requirements-lock.txt`
and `.venv/bin/pip install -e . --no-deps`.
