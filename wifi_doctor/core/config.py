"""Paths and measurement profiles."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, replace
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .privacy import RedactingFilter

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOG_MAX_BYTES = 2_000_000


def data_dir() -> Path:
    return Path(os.environ.get("WIFI_DOCTOR_HOME", PROJECT_ROOT / "data"))


def db_path() -> Path:
    return data_dir() / "wifi_doctor.sqlite3"


def reports_dir() -> Path:
    return Path(os.environ.get("WIFI_DOCTOR_REPORTS", PROJECT_ROOT / "reports"))


def salt_path() -> Path:
    return data_dir() / ".salt"


@dataclass(frozen=True)
class Profile:
    """How many repetitions each diagnostic performs."""
    name: str = "full"
    ping_count: int = 100
    ping_interval_s: float = 0.2
    gateway_ping_count: int = 150
    internet_targets: tuple[str, ...] = ("1.1.1.1", "8.8.8.8", "9.9.9.9")
    dns_public_resolvers: tuple[str, ...] = ("1.1.1.1", "8.8.8.8", "9.9.9.9")
    dns_domains: tuple[str, ...] = ("example.com", "wikipedia.org", "apple.com", "google.com", "github.com")
    dns_rounds: int = 3
    dns_uncached_queries: int = 6
    traceroute_targets: tuple[str, ...] = ("1.1.1.1", "8.8.8.8")
    traceroute_max_hops: int = 20
    wifi_samples: int = 6
    wifi_sample_interval_s: float = 2.0
    iface_window_s: float = 10.0
    speed_rounds: int = 3
    speed_cross_check: bool = True
    cross_check_bytes: int = 25_000_000
    devices_bonjour_s: float = 4.0
    devices_max_hosts: int = 1024


FULL = Profile()
QUICK = replace(FULL, name="quick", ping_count=30, gateway_ping_count=40, internet_targets=("1.1.1.1", "8.8.8.8"),
                dns_rounds=2, dns_uncached_queries=3, dns_domains=("example.com", "wikipedia.org", "apple.com"),
                traceroute_targets=("1.1.1.1",), wifi_samples=3, iface_window_s=5.0, speed_rounds=1,
                speed_cross_check=False)
PROFILES = {"full": FULL, "quick": QUICK}


def setup_logging(verbose: bool = False) -> Path:
    log_dir = data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "wifi-doctor.log"
    root = logging.getLogger()
    # Debug detail is kept for WiFi Doctor only: libraries (matplotlib alone wrote 98 % of the
    # file) log from WARNING up.
    root.setLevel(logging.WARNING)
    logging.getLogger("wifi_doctor").setLevel(logging.DEBUG)
    for h in list(root.handlers):
        root.removeHandler(h)
    fh = RotatingFileHandler(log_file, maxBytes=LOG_MAX_BYTES, backupCount=2, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    fh.addFilter(RedactingFilter())
    root.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setLevel(logging.DEBUG if verbose else logging.WARNING)
    sh.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    sh.addFilter(RedactingFilter())
    root.addHandler(sh)
    return log_file
