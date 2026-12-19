# WiFi Doctor: performance and dependencies (2026-12-18)

MacBook Pro M4, macOS 15.5, Python 3.14.6. Old and new code were run alternately on a copy of the database
(8 runs, 19,021 raw samples). Two values are two passes.

| Measure | Before | After |
|---|---|---|
| PDF, French | 440 / 441 ms | 456 / 460 ms |
| PDF, English | 418 / 428 ms | 455 / 441 ms |
| PDF, Arabic | 601 / 661 ms | 568 / 498 ms |
| Log written by 24 PDFs | 2,628 KB | **0 KB** |
| Overview page, rerun | 61 / 67 ms | 62 / 63 ms |

- Arabic is faster (roughly 5 to 25 %, the passes vary) because repeated words are shaped once.
- French and English are slightly **slower** (about 3 to 9 %): the report now includes the optimization catalogue.
- The dashboard was already fast; nothing measurable changed there.

## Dependencies

| Package | Size | Measured effect | Decision |
|---|---|---|---|
| watchdog 7.1.1 | 1 MB | Idle CPU 0.55 % with and without it | Installed because it was requested. Streamlit uses it, with no measurable saving |
| orjson | 376 KB | 0.298 → 0.125 ms in total | Not added: the gain is invisible |
| polars | 154 MB | 0.458 → 0.386 ms, but +851 ms at import | Not added: slower overall |

No Xcode, system package or AI model was installed. Exact versions: `requirements-lock.txt`.
