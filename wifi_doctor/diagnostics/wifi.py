"""Wi-Fi signal quality, nearby networks / channel congestion and band analysis.

Uses unprivileged `system_profiler` only. Live CoreWLAN scanning (needs Location
Services) and `wdutil` (needs sudo) are separate, optional sources; see
`wifi_doctor.diagnostics.privileged` for the manual wdutil import.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Callable

from ..collectors.system_profiler import WifiSnapshot, parse_system_profiler
from ..core import stats
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext, Status
from ..core.runner import Runner
from .base import unavailable_module
from .channels import DFS_5G, analyze_scan, merge_neighbours

SRC = "system_profiler SPAirPortDataType"
SCAN_SRC = "system_profiler cached scan"


class WifiDiagnostic:
    name = "wifi"
    description = "Signal/noise sampled over time, link rate, nearby networks, channel and band analysis"

    def __init__(self, sleep: Callable[[float], None] = time.sleep):
        self._sleep = sleep

    def sample(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> tuple[list[WifiSnapshot], list[str]]:
        snaps, errors = [], []
        for i in range(profile.wifi_samples):
            r = runner.run(["system_profiler", "SPAirPortDataType", "-json"], timeout=30)
            if r.ok:
                s = parse_system_profiler(r.stdout, ctx.interface)
                if s.error:
                    errors.append(s.error)
                elif s.connected:
                    snaps.append(s)
            else:
                errors.append(r.error or f"exit {r.returncode}")
            if i < profile.wifi_samples - 1:
                self._sleep(profile.wifi_sample_interval_s)
        return snaps, errors

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        if not ctx.is_wifi:
            return unavailable_module(self.name, "active interface is not a connected Wi-Fi interface")
        res = ModuleResult(self.name)
        snaps, errors = self.sample(ctx, runner, profile)
        res.errors.extend(errors)
        if not snaps:
            res.unavailable("rssi_dbm", "no Wi-Fi snapshot could be read", source=SRC, unit="dBm")
            return res.finish()
        self._signal(res, snaps)
        self._scan(res, snaps)
        return res.finish()

    def _signal(self, res: ModuleResult, snaps: list[WifiSnapshot]) -> None:
        rssi = [s.rssi_dbm for s in snaps if s.rssi_dbm is not None]
        noise = [s.noise_dbm for s in snaps if s.noise_dbm is not None]
        snr = [s.snr_db for s in snaps if s.snr_db is not None]
        rate = [s.tx_rate_mbps for s in snaps if s.tx_rate_mbps is not None]
        if rssi:
            res.add("rssi_dbm", stats.median(rssi), "dBm", source=SRC, samples=rssi)
            res.add("rssi_min_dbm", min(rssi), "dBm", source=SRC, n=len(rssi))
            if len(rssi) >= 2:
                res.add("rssi_stdev_db", stats.stdev(rssi), "dB", source=SRC, n=len(rssi))
        else:
            res.unavailable("rssi_dbm", "signal not reported", source=SRC, unit="dBm")
        if noise:
            res.add("noise_dbm", stats.median(noise), "dBm", source=SRC, samples=noise)
        if snr:
            res.add("snr_db", stats.median(snr), "dB", source=SRC, samples=snr, detail="RSSI - noise")
        if rate:
            res.add("tx_rate_mbps", stats.median(rate), "Mbps", source=SRC, samples=rate,
                    detail="PHY transmit rate (link rate, not throughput)")
        last = snaps[-1]
        if last.mcs is not None:
            res.add("mcs_index", last.mcs, "", source=SRC)
        if last.channel:
            res.add("channel", last.channel.number, "", source=SRC,
                    detail=f"{last.channel.band} GHz, {last.channel.width_mhz} MHz")
            res.add("band", last.channel.band, "GHz", source=SRC)
            res.add("channel_width_mhz", last.channel.width_mhz, "MHz", source=SRC)
            res.add("dfs_channel", "yes" if last.channel.band == "5" and last.channel.number in DFS_5G else "no",
                    source=SRC)
        for metric, val in (("phy_mode", last.phy_mode), ("security", last.security)):
            if val:
                res.add(metric, val, source=SRC)
        channels = Counter((s.channel.number, s.channel.band) for s in snaps if s.channel)
        res.add("channel_changes", len(channels) - 1, "", source=SRC, n=len(snaps),
                detail="distinct channels seen while sampling minus one (roaming / band steering)")
        res.facts["card_type"] = last.card_type
        res.facts["supported_phy"] = last.supported_phy
        res.facts["country"] = last.country
        res.facts["supported_channels"] = [f"{c.number} ({c.band} GHz)" for c in last.supported_channels]

    def _scan(self, res: ModuleResult, snaps: list[WifiSnapshot]) -> None:
        last = snaps[-1]
        merged = merge_neighbours([s.neighbours for s in snaps])
        a = analyze_scan(last.ssid, last.channel, merged, last.supported_channels)
        detail = "union of cached scans; no live scan without Location Services"
        res.add("neighbour_networks", a.total, "networks", status=Status.ESTIMATED, source=SCAN_SRC,
                n=len(snaps), detail=detail)
        res.add("neighbours_24ghz", a.by_band.get("2.4", 0), "networks", status=Status.ESTIMATED, source=SCAN_SRC)
        res.add("neighbours_5ghz", a.by_band.get("5", 0), "networks", status=Status.ESTIMATED, source=SCAN_SRC)
        res.add("overlapping_networks", len(a.cochannel), "networks", status=Status.ESTIMATED, source=SCAN_SRC,
                detail="neighbours whose channel/width overlaps the current channel (suspect entries excluded)")
        res.add("suspect_scan_entries", a.suspect, "entries", status=Status.ESTIMATED, source=SCAN_SRC,
                detail="SSID name contradicts reported band (cached-scan mix-up)")
        known_rssi = [n for n in a.cochannel if n["rssi_dbm"] is not None]
        if not known_rssi:
            res.unavailable("overlapping_networks_rssi", "neighbour signal strength not exposed without "
                            "Location Services or sudo wdutil", source=SCAN_SRC, unit="dBm")
        res.unavailable("channel_utilisation_pct", "airtime utilisation (CCA) needs `sudo wdutil info` "
                        "(manual import)", source="wdutil", unit="%")
        res.facts["networks"] = a.networks
        res.facts["channels_24_occupancy"] = a.channels_24
        res.facts["blocks_5g_80"] = a.blocks_5g_80
        res.facts["scan_observations"] = len(snaps)
        if a.suspect:
            res.notes.append(f"{a.suspect} scan entries have an SSID that contradicts their band; macOS cached "
                             "scan data is unreliable without BSSIDs. They are excluded from overlap counts.")
