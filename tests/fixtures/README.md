# Fixtures

- `wdutil_macos15_template.txt`: **not a capture.** Layout rebuilt from the format strings compiled into
  macOS 15.5 (24F74) (`"    CCA                  : %i %%\n"` …), filled with made-up values and
  documentation addresses. `sudo wdutil info` needs the administrator password, so only the user can make
  a real capture; importing one writes an identifier-free copy to `data/wdutil-captures/`, which can be
  added here.
- `wdutil_usage.txt`: real output of `wdutil info` run **without** `sudo` on this macOS version.
- `wdutil_info.txt`: older synthetic sample.
