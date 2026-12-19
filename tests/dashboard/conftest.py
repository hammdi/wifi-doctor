from __future__ import annotations

import re
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from tests.conftest import FakeRunner, cmd, fx, standard_handlers
from wifi_doctor.core.config import FULL
from wifi_doctor.core.runner import CommandResult
from wifi_doctor.diagnostics.privileged import import_wdutil
from wifi_doctor.core.models import NetworkContext, RunResult, utcnow
from wifi_doctor.engine import run_diagnostics
from wifi_doctor.storage import Database

PAGES = ["overview", "speed", "latency", "wifi", "devices", "dns", "history", "experiments", "reports",
         "optimization", "assistant", "learn", "settings"]
DATA_PAGES = PAGES[:9] + ["optimization"]  # pages that show an empty state without measurements
MAC_RE = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{1,2}:){5}[0-9A-Fa-f]{1,2}(?![0-9A-Fa-f:])")
PROFILE = replace(FULL, wifi_samples=2, wifi_sample_interval_s=0, iface_window_s=0, speed_rounds=2, dns_rounds=2,
                  dns_uncached_queries=2, dns_domains=("example.com", "apple.com"),
                  internet_targets=("1.1.1.1", "8.8.8.8"), traceroute_targets=("8.8.8.8",),
                  dns_public_resolvers=("1.1.1.1",))


def render_page(page: str, lang: str = "en"):
    """Script executed by AppTest: renders one dashboard page in one language."""
    import importlib
    from wifi_doctor.i18n import set_lang
    set_lang(lang)
    importlib.import_module(f"wifi_doctor.dashboard.views.{page}").render()


def page_test(page: str, lang: str = "en", **state) -> AppTest:
    at = AppTest.from_function(render_page, args=(page, lang), default_timeout=30)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run()


def all_text(at: AppTest) -> str:
    parts: list[str] = []
    for kind in ("title", "header", "subheader", "markdown", "caption", "info", "warning", "success", "error",
                 "code", "text"):
        parts += [str(e.value) for e in getattr(at, kind)]
    parts += [f"{m.label} {m.value}" for m in at.metric]
    parts += [e.label for e in at.expander]
    parts += [df.value.to_string() for df in at.dataframe]
    return "\n".join(parts)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("WIFI_DOCTOR_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("WIFI_DOCTOR_REPORTS", str(tmp_path / "reports"))
    # tests never talk to a real local AI model: port 9 (discard) refuses connections
    monkeypatch.setenv("WIFI_DOCTOR_OLLAMA_URL", "http://127.0.0.1:9")
    import streamlit as st
    st.cache_data.clear()
    # profiles used in these tests have zero sampling intervals, so nothing sleeps
    return tmp_path


def _save(home, runs: list[RunResult]) -> None:
    db = Database(home / "data" / "wifi_doctor.sqlite3")
    for r in runs:
        db.save_run(r)
    db.close()


@pytest.fixture
def populated(home):
    runs = []
    for label in ("baseline", "baseline", "baseline", "after-test", "after-test", "after-test"):
        runs.append(run_diagnostics(FakeRunner(standard_handlers()), PROFILE, b"salt", label=label))
    wd = import_wdutil(fx("wdutil_info.txt"), b"salt")
    runs.append(RunResult("wdutil-import", "manual", NetworkContext(), modules={"wifi_privileged": wd},
                          finished_at=utcnow()))
    _save(home, runs)
    return home


@pytest.fixture
def no_wifi(home):
    """Wi-Fi data not accessible (system_profiler fails, as without permissions)."""
    handlers = [(cmd("system_profiler"), CommandResult(("system_profiler",), 1, "", "denied", 0.1))] + \
        standard_handlers()
    _save(home, [run_diagnostics(FakeRunner(handlers), PROFILE, b"salt", label="baseline")])
    return home


@pytest.fixture
def partial(home):
    """A run with only the gateway module: most metrics missing."""
    _save(home, [run_diagnostics(FakeRunner(standard_handlers()), PROFILE, b"salt", label="baseline",
                                 modules=["gateway"])])
    return home
