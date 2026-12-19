"""Optional, manual privileged Wi-Fi diagnostic: import of `sudo wdutil info` output."""

from __future__ import annotations

from ..collectors.wdutil import EXPLANATION, parse_wdutil_info
from ..core.models import ModuleResult, Status
from ..core.privacy import hash_identifier

SRC = "sudo wdutil info (manual import)"
__all__ = ["EXPLANATION", "SRC", "import_wdutil"]

_INVALID = {"unit": "value has an unexpected unit in wdutil output", "range": "value out of range in wdutil output"}


def import_wdutil(text: str, salt: bytes) -> ModuleResult:
    """Structured result of one capture. ``facts["problem"]`` says why nothing was usable."""
    info = parse_wdutil_info(text)
    res = ModuleResult("wifi_privileged")
    if info.problem:
        res.facts["problem"] = info.problem
        res.unavailable("cca_pct", "no WIFI section found in the provided text" if not info.found_wifi_section
                        else "Wi-Fi off or not associated in wdutil output", source=SRC, unit="%")
        res.errors.append(f"nothing to import from the provided text ({info.problem})")
        return res.finish()
    res.facts["recognised_by"] = info.recognised_by
    for metric, attr, unit in (("rssi_dbm", "rssi_dbm", "dBm"), ("noise_dbm", "noise_dbm", "dBm"),
                               ("cca_pct", "cca_pct", "%"), ("tx_rate_mbps", "tx_rate_mbps", "Mbps"),
                               ("mcs_index", "mcs", ""), ("nss", "nss", "streams"),
                               ("guard_interval_ns", "guard_interval_ns", "ns")):
        val = getattr(info, attr)
        if val is not None:
            res.add(metric, val, unit, source=SRC, n=1)
        elif attr in info.invalid:
            res.unavailable(metric, _INVALID[info.invalid[attr]], source=SRC, unit=unit)
        elif metric == "cca_pct" and not info.cca_present:
            res.unavailable(metric, "this wdutil output has no CCA line", source=SRC, unit=unit)
        else:
            res.unavailable(metric, "field absent or redacted in wdutil output", source=SRC, unit=unit)
    for metric, text_val in (("phy_mode", info.phy_mode), ("channel", info.channel), ("country", info.country),
                             ("security", info.security)):
        if text_val:
            res.add(metric, text_val, source=SRC)
    if info.rssi_dbm is not None and info.noise_dbm is not None:
        res.add("snr_db", info.rssi_dbm - info.noise_dbm, "dB", source=SRC, n=1)
    if info.bssid and ":" in info.bssid:
        res.add("bssid_hash", hash_identifier(info.bssid, salt), source=SRC,
                detail="salted hash; raw BSSID discarded")
    else:
        res.add("bssid_hash", None, status=Status.UNAVAILABLE, source=SRC, detail="BSSID not present")
    res.notes.append("Single snapshot: import several captures at different times for a trend.")
    return res.finish()
