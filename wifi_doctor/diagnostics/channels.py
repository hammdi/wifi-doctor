"""Channel overlap and occupancy analysis (pure functions).

Frequency maths:
  2.4 GHz: centre = 2407 + 5*ch MHz (ch 14 = 2484). 40 MHz networks: the secondary
           channel side is unknown from system_profiler, so +/-30 MHz is assumed.
  5 GHz:   centre = 5000 + 5*ch. 40/80/160 MHz networks occupy the standard bonded
           block containing the primary channel.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..collectors.system_profiler import Channel, Neighbour

BLOCKS_5G = {
    40: [36, 44, 52, 60, 100, 108, 116, 124, 132, 140, 149, 157],
    80: [36, 52, 100, 116, 132, 149],
    160: [36, 100],
}
DFS_5G = set(range(52, 145))
_NAME_24 = re.compile(r"(?<![0-9])2[.,]?4\s*G", re.I)
_NAME_5 = re.compile(r"(?<![0-9.,])5\s*G(?![0-9])", re.I)


def interval(ch: Channel) -> tuple[float, float]:
    if ch.band == "2.4":
        centre = 2484 if ch.number == 14 else 2407 + 5 * ch.number
        half = 30 if ch.width_mhz >= 40 else 11  # 22 MHz DSSS mask for legacy-compatible 20 MHz
        return centre - half, centre + half
    if ch.band == "5":
        width = ch.width_mhz if ch.width_mhz in BLOCKS_5G else 20
        if width == 20:
            centre = 5000 + 5 * ch.number
            return centre - 10, centre + 10
        start = max((b for b in BLOCKS_5G[width] if b <= ch.number), default=ch.number)
        low = 5000 + 5 * start - 10
        return low, low + width
    centre = 5950 + 5 * ch.number  # 6 GHz
    return centre - ch.width_mhz / 2, centre + ch.width_mhz / 2


def overlaps(a: Channel, b: Channel) -> bool:
    if a.band != b.band:
        return False
    a0, a1 = interval(a)
    b0, b1 = interval(b)
    return a0 < b1 and b0 < a1


def name_band_mismatch(n: Neighbour) -> bool:
    """SSID name advertises one band but the scan reports the other: a sign of the
    cached-scan/BSSID-redaction mix-up seen on macOS 14.4+."""
    if not n.channel:
        return False
    if n.channel.band == "5" and _NAME_24.search(n.ssid) and not _NAME_5.search(n.ssid):
        return True
    if n.channel.band == "2.4" and _NAME_5.search(n.ssid) and not _NAME_24.search(n.ssid):
        return True
    return False


@dataclass
class ScanAnalysis:
    networks: list[dict]
    total: int
    by_band: dict[str, int]
    cochannel: list[dict]
    suspect: int
    channels_24: dict[int, int]
    blocks_5g_80: dict[int, dict]


def merge_neighbours(observations: list[list[Neighbour]]) -> list[Neighbour]:
    """Union of several cached scans, de-duplicated on (ssid, channel, band)."""
    seen: dict[tuple, Neighbour] = {}
    for obs in observations:
        for n in obs:
            key = (n.ssid, n.channel.number if n.channel else None, n.channel.band if n.channel else None)
            prev = seen.get(key)
            if prev is None or (prev.rssi_dbm is None and n.rssi_dbm is not None):
                seen[key] = n
    return list(seen.values())


def analyze_scan(own_ssid: str | None, own: Channel | None, neighbours: list[Neighbour],
                 supported: list[Channel]) -> ScanAnalysis:
    nets: list[dict] = []
    cochannel: list[dict] = []
    by_band: dict[str, int] = {}
    suspect = 0
    ch24: dict[int, int] = {1: 0, 6: 0, 11: 0}
    supported_5 = {c.number for c in supported if c.band == "5"}
    blocks = {b: {"channels": [b, b + 4, b + 8, b + 12], "networks": 0, "dfs": b in DFS_5G}
              for b in BLOCKS_5G[80] if all(c in supported_5 for c in (b, b + 4, b + 8, b + 12))}
    for n in neighbours:
        if not n.channel:
            continue
        is_self = own is not None and n.ssid == own_ssid and n.channel.number == own.number \
            and n.channel.band == own.band
        sus = name_band_mismatch(n)
        suspect += sus
        ov = (own is not None and not is_self and not sus and overlaps(own, n.channel))
        d = {"ssid": n.ssid, "channel": n.channel.number, "band": n.channel.band,
             "width_mhz": n.channel.width_mhz, "rssi_dbm": n.rssi_dbm, "self": is_self,
             "suspect": sus, "overlaps_current": ov}
        nets.append(d)
        if is_self:
            continue
        by_band[n.channel.band] = by_band.get(n.channel.band, 0) + 1
        if ov:
            cochannel.append(d)
        if sus:
            continue
        if n.channel.band == "2.4":
            for c in ch24:
                if overlaps(Channel(c, "2.4", 20), n.channel):
                    ch24[c] += 1
        elif n.channel.band == "5":
            for b, info in blocks.items():
                if overlaps(Channel(b, "5", 80), n.channel):
                    info["networks"] += 1
    return ScanAnalysis(nets, sum(by_band.values()), by_band, cochannel, suspect, ch24, blocks)
