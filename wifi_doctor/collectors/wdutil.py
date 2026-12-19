"""Parser for `sudo wdutil info` output, imported manually by the user.

WiFi Doctor never runs sudo and never sees a password. The user runs
    sudo wdutil info | wifi-doctor wdutil-import -
(or saves to a file) and only a whitelist of radio metrics is parsed. MAC
addresses, BSSIDs, IP addresses and SSIDs in the text are discarded; the BSSID
is reduced to a salted hash.

Output format. The labels come from the format strings compiled into macOS 15.5
(24F74), e.g. ``"    CCA                  : %i %%\\n"``: they are plain C strings, so the
output is English whatever the system language. Without ``sudo`` the command prints only
its usage text. Copying from a terminal or an editor can change the indentation, the
spaces or the ruler lines, so none of those is required here; the *units* are, which is
what prevents a channel number, a width or a link rate from being read as channel use.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

EXPLANATION = """\
`sudo wdutil info` exposes radio details that macOS hides from unprivileged tools:

  CCA (Clear Channel Assessment)  % of time the radio sensed the channel busy.
                                  The most direct airtime-congestion metric
                                  available on macOS; unavailable otherwise.
  BSSID                           Identifies which access point / radio you are
                                  associated with (stored only as a salted hash).
  NSS                             Spatial streams in use (1 vs 2 matters a lot).
  MCS index / Guard interval      Modulation actually negotiated.
  RSSI / Noise / Tx rate          Driver-level values (cross-checks system_profiler).
  Channel (e.g. 5g36/80)          Band, primary channel and width.

WiFi Doctor never runs sudo itself and never asks for or stores your password.
Only the fields above are parsed; everything else in the output is discarded.
A copy of the Wi-Fi section with every identifier removed is kept locally.
"""

# label (case-insensitive) -> (attribute, required value pattern, accepted range)
_INT = r"^(-?\d+(?:[.,]\d+)?)"
_NUMERIC: dict[str, tuple[str, re.Pattern[str], tuple[float, float]]] = {
    "rssi": ("rssi_dbm", re.compile(_INT + r"\s*dBm\b", re.I), (-120, -1)),
    "noise": ("noise_dbm", re.compile(_INT + r"\s*dBm\b", re.I), (-130, -1)),
    "cca": ("cca_pct", re.compile(_INT + r"\s*%"), (0, 100)),
    "tx rate": ("tx_rate_mbps", re.compile(_INT + r"\s*Mbps\b", re.I), (0.1, 100_000)),
    "mcs index": ("mcs", re.compile(_INT + r"\s*$"), (0, 31)),
    "guard interval": ("guard_interval_ns", re.compile(_INT + r"\s*(?:ns)?$"), (1, 10_000)),
    "nss": ("nss", re.compile(_INT + r"\s*$"), (1, 16)),
}
_TEXT = {"phy mode": "phy_mode", "channel": "channel", "country code": "country", "bssid": "bssid",
         "security": "security", "op mode": "op_mode", "power": "power"}
_EMPTY = {"", "none", "n/a", "<redacted>", "redacted", "(null)", "-"}
# Headings printed by wdutil; anything else on a line of its own between rulers also ends a section.
_WIFI_HEADINGS = {"wifi", "wi-fi"}
_OTHER_HEADINGS = {"network", "bluetooth", "awdl", "power", "hardware", "system", "wifi faults last hour",
                   "wifi recoveries last hour", "wifi link tests last hour"}
_RULER = re.compile(r"^[\s—–\-_=─━*]{4,}$")
_DECOR = "—–-_=─━*#: \t"
_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9 ./()\[\]-]*?)\s*[:：]\s*(.*?)\s*$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# Fields that only the WIFI section prints with these units: enough to recognise a partial paste.
_SIGNATURE = {"rssi_dbm", "noise_dbm", "cca_pct", "tx_rate_mbps", "mcs", "nss"}

PROBLEMS = ("empty", "usage", "sudo", "command_only", "own_output", "wifi_off", "not_associated", "no_section")


@dataclass
class WdutilInfo:
    rssi_dbm: float | None = None
    noise_dbm: float | None = None
    cca_pct: float | None = None
    tx_rate_mbps: float | None = None
    mcs: float | None = None
    nss: float | None = None
    guard_interval_ns: float | None = None
    phy_mode: str | None = None
    channel: str | None = None
    country: str | None = None
    security: str | None = None
    op_mode: str | None = None
    power: str | None = None
    bssid: str | None = field(default=None, repr=False)  # raw value: caller must hash it and drop it
    found_wifi_section: bool = False
    recognised_by: str = ""                     # "heading" | "fields" (partial paste without heading)
    invalid: dict[str, str] = field(default_factory=dict)   # attribute -> "unit" | "range"
    cca_present: bool = False                   # a CCA line exists, whatever its value
    problem: str = ""                           # one of PROBLEMS when nothing usable was found


def decode(raw: bytes | str) -> str:
    """Text of an uploaded/piped capture (UTF-8, or UTF-16 as some editors save it)."""
    if isinstance(raw, str):
        return raw
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def _clean(text: str) -> list[str]:
    text = _ANSI.sub("", text).replace("\ufeff", "").replace("\x00", "")
    return [re.sub(r"[\u00a0\u2007\u202f\t]", " ", ln).rstrip() for ln in text.splitlines()]


def _heading(line: str, prev_ruler: bool, next_ruler: bool) -> str | None:
    """Normalised section name, or None when the line is not a heading."""
    if ":" in line.strip(_DECOR) or _RULER.match(line):
        return None
    name = re.sub(r"\s+", " ", line.strip(_DECOR)).casefold()
    if not name:
        return None
    if name in _WIFI_HEADINGS:
        return "wifi"
    if name in _OTHER_HEADINGS or (prev_ruler and next_ruler):
        return name
    return None


def _sections(lines: list[str]) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = [("", [])]
    for i, ln in enumerate(lines):
        prev_r = i > 0 and bool(_RULER.match(lines[i - 1]))
        next_r = i + 1 < len(lines) and bool(_RULER.match(lines[i + 1]))
        h = _heading(ln, prev_r, next_r)
        if h is not None:
            out.append((h, []))
        else:
            out[-1][1].append(ln)
    return out


def _parse_fields(lines: list[str]) -> WdutilInfo:
    info = WdutilInfo()
    seen: set[str] = set()
    for ln in lines:
        m = _LINE.match(ln)
        if not m:
            continue
        key, value = re.sub(r"\s+", " ", m.group(1)).casefold(), m.group(2)
        if key in seen:  # the first occurrence is the infrastructure Wi-Fi interface
            continue
        if key in _NUMERIC:
            seen.add(key)
            attr, pattern, (lo, hi) = _NUMERIC[key]
            info.cca_present |= key == "cca"
            if value.casefold() in _EMPTY:
                continue
            n = pattern.match(value)
            if n is None:
                info.invalid[attr] = "unit"
                continue
            v = float(n.group(1).replace(",", "."))
            if lo <= v <= hi:
                setattr(info, attr, v)
            else:
                info.invalid[attr] = "range"
        elif key in _TEXT:
            seen.add(key)
            if value.casefold() not in _EMPTY:
                setattr(info, _TEXT[key], value)
    return info


def _diagnose(text: str) -> str:
    """Why a text holds no Wi-Fi section, so the user gets an actionable message."""
    low = text.casefold()
    if not low.strip():
        return "empty"
    if "usage: sudo wdutil" in low or "sudo wdutil diagnose [-q]" in low:
        return "usage"
    if re.search(r"sorry, try again|incorrect password|a password is required|a terminal is required|"
                 r"not in the sudoers|not allowed to run sudo", low):
        return "sudo"
    if "wifi_privileged" in low or re.search(r"^\s*(rssi_dbm|cca_pct)\s", low, re.M):
        return "own_output"
    if len(low.split()) <= 12 and "wdutil info" in low:
        return "command_only"
    return "no_section"


def parse_wdutil_info(text: str) -> WdutilInfo:
    lines = _clean(text)
    sections = _sections(lines)
    wifi = [body for name, body in sections if name == "wifi"]
    if wifi:
        info = _parse_fields(wifi[0])
        info.found_wifi_section, info.recognised_by = True, "heading"
        radio = info.rssi_dbm is not None or info.cca_pct is not None or info.channel is not None
        if not radio:
            off = (info.power or "").casefold().startswith("off")
            info.problem = "wifi_off" if off else "not_associated"
        return info
    # Partial paste: accept a headless block only if several radio fields carry the right units.
    info = _parse_fields(sections[0][1])
    if len({a for a in _SIGNATURE if getattr(info, a) is not None}) >= 3:
        info.found_wifi_section, info.recognised_by = True, "fields"
        return info
    return WdutilInfo(problem=_diagnose(text))


_KEEP = set(_NUMERIC) | {"phy mode", "channel", "country code", "security", "op mode", "power", "scan cache count"}


def sanitized_copy(text: str) -> str:
    """The Wi-Fi section reduced to non-identifying lines (whitelist, not blacklist).

    Nothing is kept from other sections; inside the section, only whitelisted labels keep
    their value and every other label is kept with ``<removed>`` so the layout stays visible.
    """
    sections = _sections(_clean(text))
    body = next((b for n, b in sections if n == "wifi"), sections[0][1])
    out = ["WIFI"]
    for ln in body:
        m = _LINE.match(ln)
        if not m:
            continue
        key = re.sub(r"\s+", " ", m.group(1))
        # ":" cannot occur in a whitelisted value: drop anything that looks like an address
        value = m.group(2) if key.casefold() in _KEEP and not re.search(r"[0-9a-f]{2}:[0-9a-f]{2}|\d+\.\d+\.\d+", m.group(2), re.I) else "<removed>"
        out.append(f"    {key:<20} : {value}")
    return "\n".join(out) + "\n"
