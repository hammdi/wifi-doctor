# WiFi Doctor: test report (v0.3.0, 2026-12-18)

MacBook Pro M4, macOS 15.5, Python 3.14.6.

| Check | Result |
|---|---|
| Offline tests | **399 passed, 0 failed, 0 skipped** |
| Live tests (real network) | 4 exist, **not run**: no network diagnostics were to be started |
| ruff | No problem (`reports/` and `data/` excluded) |
| mypy | **92 errors in 25 files**, not fixed; mostly optional values the checker cannot narrow |
| Real CCA capture | One, made with `sudo` on macOS 15.5: imported and read correctly |

| Tests | Count | Scope |
|---|---|---|
| `unit/test_safety_privacy.py` | 41 | Read-only command list, redaction, hashing |
| `unit/test_wdutil_import.py` | 37 | CCA import: layouts, encodings, each failure reason, privacy, use by plan, PDF and assistant |
| `unit/test_assistant.py` | 35 | Built-in answers, Ollama present, absent or failing (simulated), unsupported figures and claims |
| `unit/test_parsers.py` | 28 | macOS tool output |
| `unit/test_v03_features.py` | 24 | Explanations, plan, time of day |
| `unit/test_analysis.py` | 23 | Findings, including the M1 regression |
| `unit/test_diagnostics.py` | 22 | Each diagnostic with a fake runner |
| `unit/test_isolates.py` | 15 | `strip_isolates` (fr, en, ar, mixed, numbers, empty, null) and Arabic line order |
| `unit/test_storage_compare.py` | 12 | SQLite, per-run comparison, Holm |
| `unit/test_i18n.py` | 12 | Same keys and parameters in all three languages |
| `unit/test_catalogue.py` | 10 | Verdicts and ordering |
| `unit/test_stats.py` | 9 | Statistics |
| `unit/test_channels.py` | 5 | Channel overlap |
| `integration/test_pipeline.py` | 4 | Engine and CLI with a fake runner |
| `dashboard/test_pages.py` | 39 | Every page: empty, full and partial data |
| `dashboard/test_languages.py` | 34 | Pages in each language, right to left |
| `dashboard/test_reports_pdf.py` | 20 | PDF content, privacy, reproducibility, history |
| `dashboard/test_theme_devices.py` | 16 | Themes, contrast, devices |
| `dashboard/test_app_safety.py` | 13 | Local only, read-only, navigation, CLI compatibility |

## Checks on real data

| Check | Result |
|---|---|
| Final PDFs: French (22 pages), English (20), Arabic (19) | No MAC address, network name or stray control character; nothing cut at the page edge |
| Arabic reading order | 61 lines holding several numbers listed as drawn and read; 9 pages viewed at reading size. This found errors the tests had missed; they are now tested |
| 13 pages × 3 languages × 2 themes, plus the catalogue tab (84 screenshots) | No error, no horizontal overflow |
| Database against its backup | Integrity ok; runs, measurements, samples, devices and module results identical |
| CCA import | Real no-`sudo` output refused with the right reason; template imported on a copy. |

Reports and screenshots made from real measurements are not published.

## Not covered

- Browser behaviour beyond the screenshots, other macOS versions, Intel Macs.
- The quality of answers from a local AI model: checked by reading examples only.
