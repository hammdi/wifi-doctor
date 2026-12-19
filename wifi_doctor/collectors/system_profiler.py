"""Parser for `system_profiler SPAirPortDataType -json` (no special permissions).

Caveats, verified on macOS 15.5:
- The "other local networks" list comes from a cached scan and changes between
  calls; with BSSIDs redacted, names and channels are sometimes mismatched.
  Neighbour data is therefore ESTIMATED, never MEASURED.
- BSSIDs are not exposed without Location Services and are never kept here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_CHANNEL = re.compile(r"(\d+)\s*\((\d(?:\.\d)?)GHz(?:,\s*(\d+)MHz)?\)")
_SN = re.compile(r"(-?\d+)\s*dBm\s*/\s*(-?\d+)\s*dBm")


@dataclass
class Channel:
    number: int
    band: str  # "2.4" | "5" | "6"
    width_mhz: int = 20


@dataclass
class Neighbour:
    ssid: str
    channel: Channel | None
    phy_mode: str = ""
    security: str = ""
    rssi_dbm: int | None = None
    noise_dbm: int | None = None


@dataclass
class WifiSnapshot:
    interface: str | None = None
    connected: bool = False
    ssid: str | None = None
    channel: Channel | None = None
    phy_mode: str | None = None
    rssi_dbm: int | None = None
    noise_dbm: int | None = None
    tx_rate_mbps: float | None = None
    mcs: int | None = None
    security: str | None = None
    country: str | None = None
    card_type: str | None = None
    supported_phy: str | None = None
    supported_channels: list[Channel] = field(default_factory=list)
    neighbours: list[Neighbour] = field(default_factory=list)
    error: str | None = None

    @property
    def snr_db(self) -> int | None:
        if self.rssi_dbm is None or self.noise_dbm is None:
            return None
        return self.rssi_dbm - self.noise_dbm


def parse_channel(s: str | None) -> Channel | None:
    if not s:
        return None
    m = _CHANNEL.search(str(s))
    if not m:
        return None
    band = {"2": "2.4", "2.4": "2.4", "5": "5", "6": "6"}.get(m.group(2), m.group(2))
    return Channel(int(m.group(1)), band, int(m.group(3)) if m.group(3) else 20)


def _sn(s: str | None) -> tuple[int | None, int | None]:
    m = _SN.search(s or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def _strip_prefix(v: str | None, prefix: str) -> str:
    return (v or "").replace(prefix, "").replace("_", " ").strip()


def parse_system_profiler(text: str, interface: str | None = None) -> WifiSnapshot:
    try:
        d = json.loads(text)
        ifaces = d["SPAirPortDataType"][0]["spairport_airport_interfaces"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
        return WifiSnapshot(error=f"unexpected system_profiler output: {e}")
    iface = None
    for i in ifaces:
        if interface and i.get("_name") == interface:
            iface = i
            break
        if not interface and "spairport_status_information" in i:
            iface = i
            break
    if iface is None:
        return WifiSnapshot(error="Wi-Fi interface not found")
    snap = WifiSnapshot(interface=iface.get("_name"))
    snap.connected = iface.get("spairport_status_information") == "spairport_status_connected"
    snap.country = iface.get("spairport_wireless_country_code")
    snap.supported_phy = iface.get("spairport_supported_phymodes")
    card = iface.get("spairport_wireless_card_type", "")
    snap.card_type = card.replace("spairport_wireless_card_type_wifi", "Wi-Fi").strip()
    for c in iface.get("spairport_supported_channels") or []:
        ch = parse_channel(str(c))
        if ch:
            snap.supported_channels.append(ch)
    cur = iface.get("spairport_current_network_information") or {}
    if snap.connected and cur:
        snap.ssid = cur.get("_name")
        snap.channel = parse_channel(cur.get("spairport_network_channel"))
        snap.phy_mode = cur.get("spairport_network_phymode")
        snap.rssi_dbm, snap.noise_dbm = _sn(cur.get("spairport_signal_noise"))
        rate = cur.get("spairport_network_rate")
        snap.tx_rate_mbps = float(rate) if isinstance(rate, (int, float)) else None
        mcs = cur.get("spairport_network_mcs")
        snap.mcs = int(mcs) if isinstance(mcs, (int, float)) else None
        snap.security = _strip_prefix(cur.get("spairport_security_mode"), "spairport_security_mode_")
    for n in iface.get("spairport_airport_other_local_wireless_networks") or []:
        rssi, noise = _sn(n.get("spairport_signal_noise"))
        snap.neighbours.append(Neighbour(
            ssid=n.get("_name", ""),
            channel=parse_channel(n.get("spairport_network_channel")),
            phy_mode=n.get("spairport_network_phymode", ""),
            security=_strip_prefix(n.get("spairport_security_mode"), "spairport_security_mode_"),
            rssi_dbm=rssi, noise_dbm=noise,
        ))
    return snap
