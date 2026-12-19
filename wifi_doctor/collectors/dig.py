from __future__ import annotations

import re
from dataclasses import dataclass

_STATUS = re.compile(r"status:\s*([A-Z]+)")
_QTIME = re.compile(r"Query time:\s*(\d+)\s*msec")
_ANSWER = re.compile(r"ANSWER:\s*(\d+)")


@dataclass
class DigResult:
    server: str
    name: str
    status: str | None  # NOERROR, NXDOMAIN, SERVFAIL, ... or None on failure
    query_ms: float | None
    answers: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        """A response arrived (NXDOMAIN counts: the resolver answered)."""
        return self.error is None and self.status in {"NOERROR", "NXDOMAIN"} and self.query_ms is not None


def dig_command(server: str, name: str, timeout_s: int = 2) -> list[str]:
    return ["dig", f"@{server}", name, "A", "+tries=1", f"+time={timeout_s}"]


def parse_dig(text: str, server: str = "", name: str = "") -> DigResult:
    if "connection timed out" in text or "no servers could be reached" in text:
        return DigResult(server, name, None, None, error="timeout")
    st = _STATUS.search(text)
    qt = _QTIME.search(text)
    an = _ANSWER.search(text)
    if not st or not qt:
        return DigResult(server, name, st.group(1) if st else None, None, error="unparseable")
    return DigResult(server, name, st.group(1), float(qt.group(1)), int(an.group(1)) if an else 0)
