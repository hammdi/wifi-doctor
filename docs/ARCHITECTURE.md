# WiFi Doctor — Architecture

WiFi Doctor is a local, read-only macOS diagnostic tool. It is one Python package with
two front ends that share the same engine, database and report generator:

```
             ┌──────────── CLI (wifi_doctor/cli.py) ─────────────┐
             │                                                    │
  you ──►    │                         Streamlit dashboard        │
             │                         (wifi_doctor/dashboard/)   │
             └──────────────┬──────────────────────┬──────────────┘
                            │ run / import          │ read
                            ▼                       ▼
                 engine.run_diagnostics      storage.Database (SQLite)
                            │                       ▲
             diagnostics/* modules ── analysis ─────┘ save_run
                            │
                    core.runner.Runner  (allowlist, no shell, no sudo)
                            │
          ping · networkQuality · system_profiler · dig · traceroute · netstat
          arp · fping · dns-sd · route · scutil · ipconfig · curl (GET only)
```

## 1. Layers

| Layer | Package | Responsibility | Depends on |
|---|---|---|---|
| Core | `core/` | Data model (`Measurement` with status measured/estimated/unavailable, `ModuleResult`, `Issue`, `RunResult`), read-only `Runner`, statistics, privacy (hashing, log redaction), configuration and profiles; `palette.py` (colour tokens for light/dark UI and the always-light PDF); `prefs.py` (theme and user-provided facts in `data/preferences.json`, no secret fields) | — |
| Collectors | `collectors/` | Pure parsers, one per macOS tool. Text in, Python data out; no I/O | core |
| Diagnostics | `diagnostics/` | Independent modules (`interface`, `wifi`, `gateway`, `latency`, `dns`, `traceroute`, `devices`, `speed`, `privileged`). Each implements `run(ctx, runner, profile) -> ModuleResult` | core, collectors |
| Analysis | `analysis/` | Thresholds and rules that turn measurements into `Issue`s (evidence → hypothesis with confidence → action → qualitative benefit → how to verify); ranking of bottlenecks; overall health; `recommendations.py`: one playbook per issue code (layer, who acts, risk, manual action, rollback), solution ranking, the confirmed/suspected rule and the *under review* list; `cca.py`: the only source for channel use (imported, unsupported, invalid or not imported) | core |
| Storage | `storage/db.py` | SQLite: runs, module results, measurements, raw samples, issues, devices (hashed), device nicknames, experiments, saved reports (number, spec, summary, file hash) | core |
| Optimization | `optimization/` | `compare.py`: baseline vs after (one value per run, Mann-Whitney U, Holm, practical minimum change). `plan.py`: 9 guided steps. `catalogue.py`: 22 levers in 5 areas, ordered by verdict, then evidence, then benefit; no numeric score | core, storage |
| Languages | `i18n/` | `t()` and JSON catalogues for fr, en and ar; duplicate or missing keys fail the tests | — |
| Explanations | `explain/` | Plain-language meaning and indicative rating of each value | core, analysis |
| Assistant | `assistant/` | `facts.py` (numbered facts with provenance), `deterministic.py` (built-in answers), `ollama.py` (optional, 127.0.0.1 only) | analysis, storage, i18n |
| Reporting | `reporting/` | `markdown.py`: Markdown reports and the shared `fmt()` formatter. `analytics.py`: `ReportSpec` → `ReportData` (per-metric medians/ranges/CV across runs, confirmed vs suspected issues, environment, DNS, idle vs loaded, comparison, unavailable list, methodology, roadmap); no UI, no PDF code. `pdf_charts.py` (matplotlib, Agg, light palette) and `pdf.py` (reportlab platypus) render it. `service.py`: generate, number, store, regenerate | core, analysis, storage, optimization |
| Orchestration | `engine.py` | Context → modules (speed test last, as it loads the line) → analysis | all above |
| Front ends | `cli.py`, `dashboard/` | User interaction only; no diagnostic logic | all above |

## 2. Dashboard design

```
dashboard/
  app.py        entry point: st.navigation (13 pages) first, then theme.apply(), logo, sidebar
                (dark-mode switch, reload, SSID toggle, run diagnostic, read-only card), error boundary
  data.py       queries → pandas DataFrames; metric catalog with tooltips; device table (presence, nickname);
                thin wrappers for nicknames, forgetting and report generation. No Streamlit import.
  actions.py    runs and imports: run_and_store() (engine → DB → report) and import_wdutil_text()
  ui.py         shared components: KPI card (provenance, delta vs previous run, sparkline), chips, issue and
                solution cards, chart + data table, run picker, empty states
  theme.py      reads the stored theme, applies Streamlit theme options at runtime, injects CSS variables from
                core/palette.py, Plotly styling per mode
  assets/       SVG logo (light and dark) and icon
  views/        one module per page: overview, speed, latency, wifi, devices, dns, history, experiments, reports,
                optimization, assistant, learn, settings
```

Rules the dashboard follows:

- **No duplicated diagnostic logic.** Pages read what the engine stored. The only computation in
  the UI is presentation (grouping, formatting). Health levels come from `analysis/health.py`;
  verdicts come from `optimization/compare.py`.
- **Writes are limited to WiFi Doctor's own data.** Measurements: `actions.run_and_store()`. Local-only
  annotations: device nicknames, forgetting a device's stored sightings, preferences, PDF reports. None of these
  touches the network, the router or macOS settings.
- **Measurement write path.** `actions.run_and_store()` calls `engine.run_diagnostics()` with the same
  `Runner` and profiles as the CLI, guarded by a lock (one run at a time) and label validation.
  `import_wdutil_text()` reuses the CLI's whitelist parser; it never runs `sudo`.
- **Live check is not a second engine.** The Overview's live check calls `GatewayDiagnostic` and
  `LatencyDiagnostic` with a 10-ping profile and does not store the result.
- **Provenance everywhere.** Each KPI shows "◉ measured · n=… · source", "◎ estimated" or
  "○ unavailable" with the reason. Charts have a "Data table" expander, so values never depend
  on colour alone.
- **Charts.** Plotly styled explicitly by `theme.style()` for the active mode (rendered with
  `theme=None`, so they look the same everywhere); a fixed categorical order (blue, orange, green,
  yellow) with separate validated steps for light and dark; status colours reserved for state; one
  y-axis per chart; reference lines dotted and labelled.

### Theme system

- **Source of truth:** `data/preferences.json` (`core/prefs.py`, atomic write). The sidebar switch saves it in
  its `on_change` callback, so the choice survives page navigation and restarts.
- **Applying it:** `theme.apply()` runs on every script run, right after `st.navigation`: registering pages first
  keeps a bookmarked page open when the theme triggers a rerun. If the stored mode differs from Streamlit's
  current theme options, it sets `theme.base` and the colour options (`streamlit_options()`) with
  `config.set_option` and reruns once. `st.context.theme` is not used because it does not reflect runtime changes.
  For this local single-user app the theme is one app-wide setting.
- **Tokens:** `core/palette.py` holds the light and dark tokens (background, surface, border, text, muted, accent,
  grid…) and status colours. All text/surface pairs are ≥ 4.5:1 (tested). CSS variables `--wd-*` and the Plotly
  styling come from the same tokens, so there are no hardcoded colours per page.
- **PDF:** independent of the dashboard theme; always printed with the light tokens on white (tested: dark and
  light preferences produce byte-identical PDFs).

### Reports

```
ReportSpec(run_ids, title, period_label, baseline_ids, after_ids, show_ssid)
   │  analytics.build_report_data(db, spec, generated_at, prefs)     ← stored data only, raises NoData
   ▼
ReportData ── pdf.render_pdf(data, report_no) ── bytes (reportlab; charts from pdf_charts)
   │
service.generate(): next number WD-YYYY-NNNN → reports/pdf/<no>.pdf → reports table (spec, summary, sha256, pages)
service.regenerate(id): same spec → new number, regenerated_from = id; the original file is never overwritten
```

- **Confirmed vs suspected.** An issue is *confirmed* when its cause has at least medium confidence and it was seen
  in ≥ 2/3 of at least 2 runs. Everything else is *suspected* (a hypothesis to verify).
- **Correction M1.** `isp.path_dependent_throughput` ("download depends on the server") was disproved and retired: the
  25 MB Cloudflare check after an idle moment measures a burst. It is replaced by `isp.short_transfer_burst` (info, low
  confidence). Raw data is unchanged, and reports made before the correction keep their old text.
- **Reproducibility.** `invariant=1` and a timestamp fixed to `generated_at`: the same data, spec and time give the
  same bytes. PNG charts carry no software/time metadata.
- **Privacy.** A sanitiser removes MAC patterns from every string and replaces the run's SSID unless `show_ssid`.
  Metadata: title, "WiFi Doctor", version; no user name, path or network name.
- **Devices.** Report and dashboard show anonymised IDs only; nicknames are the user's own local labels.

### Right-to-left PDFs

reportlab has no bidirectional layout, so `reporting/rtl.py` places each Arabic line itself: Latin and numeric runs keep
their order, a range ("2.75 – 3.16 ms") stays whole, and punctuation at the edge of a run moves to the reading side.
Translated values are wrapped in Unicode isolates (U+2066–U+2069) for Arabic only. `i18n.strip_isolates` removes just
those four characters before drawing and keeps the others, such as the joiners Arabic needs.

### Channel use (CCA)

```
you: sudo wdutil info ──► collectors/wdutil.py ──► run with module wifi_privileged ──► analysis/cca.py
                          (whitelist, reasons)     + identifier-free copy              ├─ Wi-Fi page, plan, catalogue
                                                                                       └─ PDF, assistant
```

Channel, width and link rate are never used as a substitute. A channel change is suggested only from 3 captures up.
Public CoreWLAN has no CCA property, so it was not added.

### Assistant grounding

The model receives only numbered facts built from stored data. After the answer, figures that match no fact and claims
about the subscription are flagged. If Ollama is absent or fails, the built-in answer is used.

### Logging

`data/logs/` rotates at 2 MB with 2 backups. Third-party libraries log warnings only.

### Data flow of a dashboard-started run

1. Sidebar form → `actions.run_and_store(profile, label, modules, progress)`.
2. `engine.run_diagnostics` → `Runner` executes only allowlisted, read-only commands.
3. `analysis.analyze` → issues; `Database.save_run` → SQLite; Markdown report → `reports/`.
4. Streamlit cache is cleared; pages re-query `data.py`.

## 3. Statistics used for decisions

- **Per run:** median, p95, IQR, coefficient of variation, jitter (mean absolute difference of
  consecutive samples), loss %. Raw samples are stored.
- **Comparisons:** two-sided Mann-Whitney U (exact for small tie-free samples, normal
  approximation otherwise). The unit is the run: one value per run, because pings inside a run are not independent. Verdicts:
  - `insufficient data`: fewer than 3 runs on a side. The question cannot be answered yet.
  - `no significant change`: Holm-adjusted p ≥ 0.05. No improvement could be demonstrated.
  - `below practical threshold`: significant, but smaller than the metric's minimum meaningful change.
  - `improved` / `worse`: significant and above the minimum change.
- **Multiple testing.** One comparison tests about 15 metrics. Without a correction, two groups
  measured under identical conditions show about one chance "improved" or "worse". On this
  network's own baseline runs (#1 vs #2–#3), "Responsiveness (download)" came out "worse" at
  raw p = 0.048. Holm's step-down correction controls the family-wise error. The raw p-value
  is kept for reference; the verdict uses the adjusted one.

## 4. Safety and privacy guarantees

| Guarantee | Mechanism | Test |
|---|---|---|
| No configuration changes | `Runner` allowlist of absolute paths plus argument validators; mutating sub-commands raise `ReadOnlyViolation`; no shell | `tests/unit/test_safety_privacy.py` |
| Dashboard cannot execute commands directly | Static check: no `subprocess`, `Popen`, `os.system`, `networksetup` in dashboard code | `test_dashboard_has_no_command_execution_or_config_changes` |
| No privileged execution | `sudo` is not allowlisted; `wdutil` data is a manual paste or pipe | `test_wdutil_paste_import_discards_identifiers` |
| Local only | `.streamlit/config.toml`: `address = "localhost"`, usage statistics off; CLI passes the same flags | `test_streamlit_config_is_local_only` |
| No scanning of external networks | The `Runner` accepts `fping` targets only inside private or link-local IPv4 ranges of /22 or smaller, and rejects target files; device discovery sweeps the Mac's own subnet. Traceroute goes only to the fixed reference targets of the profile (1.1.1.1 etc.), one path each | `test_fping_allows_only_local_private_ranges`, `test_fping_rejects_external_or_large_targets` |
| No MACs/BSSIDs/passwords | Salted SHA-256 for identifiers; log redaction filter; SSID hidden in the UI by default | `test_privacy_of_all_page_text_with_ssid_hidden`, page tests scan for MAC patterns |
| PDFs private and local | Sanitiser for text; SSID only on request; neutral metadata; written to `reports/pdf/` only | `test_pdf_privacy_ssid_hidden_by_default_and_no_macs`, `test_pdf_metadata_has_no_sensitive_information` |
| No device is disconnected | "Forget" deletes local sightings only; disconnecting is a documented manual router step | `test_devices_page_forget_requires_confirmation`, `test_devices_page_disconnect_is_manual_only` |

## 5. Extension points

- **CoreWLAN live scan (deferred; signal and neighbours only, it has no CCA):** a new `diagnostics/corewlan.py` module that returns the
  same `wifi` metric names with status `measured`. `channels.py` already accepts neighbour
  RSSI and the Wi-Fi page already shows CCA and neighbour data when they are measured.
- **New diagnostic module:** implement `run(ctx, runner, profile)`, add it to `MODULE_ORDER`,
  add catalog entries in `dashboard/data.py` for tooltips and history.
- **Optimization experiments (none started):** guided, manual optimization steps that reuse the
  Experiments comparison for before/after verification; each can be documented with a comparison PDF.
