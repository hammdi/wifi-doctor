"""Live tests against the real Mac/network. Skipped by default; run: pytest -m live"""

import pytest

from wifi_doctor.core.config import QUICK
from wifi_doctor.core.runner import Runner
from wifi_doctor.diagnostics.context import discover_context
from wifi_doctor.diagnostics.dns import DnsDiagnostic
from wifi_doctor.diagnostics.gateway import GatewayDiagnostic
from wifi_doctor.diagnostics.wifi import WifiDiagnostic

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def live_ctx():
    return discover_context(Runner())


def test_context(live_ctx):
    assert live_ctx.interface and live_ctx.gateway and live_ctx.cidr


def test_gateway_ping(live_ctx):
    r = GatewayDiagnostic().run(live_ctx, Runner(), QUICK)
    assert r.value("rtt_median_ms", "gateway") is not None


def test_wifi_snapshot(live_ctx):
    if not live_ctx.is_wifi:
        pytest.skip("not on Wi-Fi")
    r = WifiDiagnostic(sleep=lambda s: None).run(live_ctx, Runner(), QUICK)
    assert r.value("rssi_dbm") is not None


def test_dns(live_ctx):
    r = DnsDiagnostic().run(live_ctx, Runner(), QUICK)
    assert r.value("dns_failure_pct", live_ctx.dns_servers[0]) is not None
