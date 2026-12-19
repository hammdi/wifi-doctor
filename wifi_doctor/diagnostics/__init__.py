"""Independent diagnostic modules. Each implements `run(ctx, runner, profile) -> ModuleResult`
and can be executed and tested on its own."""

from __future__ import annotations

from .base import Diagnostic
from .devices import DevicesDiagnostic
from .dns import DnsDiagnostic
from .gateway import GatewayDiagnostic
from .interface import InterfaceDiagnostic
from .latency import LatencyDiagnostic
from .speed import SpeedDiagnostic
from .traceroute import TracerouteDiagnostic
from .wifi import WifiDiagnostic

# Execution order: passive/light tests first, the bandwidth-heavy speed test last so
# it cannot disturb the other measurements.
MODULE_ORDER = ["interface", "wifi", "gateway", "latency", "dns", "traceroute", "devices", "speed"]


def build_modules(salt: bytes) -> dict[str, Diagnostic]:
    return {
        "interface": InterfaceDiagnostic(),
        "wifi": WifiDiagnostic(),
        "gateway": GatewayDiagnostic(),
        "latency": LatencyDiagnostic(),
        "dns": DnsDiagnostic(),
        "traceroute": TracerouteDiagnostic(),
        "devices": DevicesDiagnostic(salt),
        "speed": SpeedDiagnostic(),
    }
