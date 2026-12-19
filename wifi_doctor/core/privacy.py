"""Privacy helpers: redaction for logs and salted hashing of hardware identifiers.

Policy:
- MAC addresses and BSSIDs are never written to logs, reports or the database in
  clear text. The database stores a salted SHA-256 prefix (stable per install, so
  devices can be tracked across runs without storing the address).
- SSIDs are registered as secrets and redacted from logs. They are stored only in
  the local SQLite database and shown in local reports.
- Wi-Fi passwords are never read: no tool used by WiFi Doctor exposes them.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import threading
from pathlib import Path

MAC_RE = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{1,2}[:-]){5}[0-9A-Fa-f]{1,2}(?![0-9A-Fa-f:])")

_secrets: set[str] = set()
_lock = threading.Lock()


def register_secret(value: str | None) -> None:
    """Register a string (e.g. an SSID) that must never appear in logs."""
    if value and len(value) >= 3:
        with _lock:
            _secrets.add(value)


def redact(text: str) -> str:
    text = MAC_RE.sub("<mac>", text)
    with _lock:
        for s in sorted(_secrets, key=len, reverse=True):
            text = text.replace(s, "<redacted>")
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover - malformed log call
            return True
        record.msg = redact(msg)
        record.args = ()
        return True


def normalize_mac(mac: str) -> str:
    parts = re.split(r"[:-]", mac.strip().lower())
    return ":".join(p.zfill(2) for p in parts)


def is_locally_administered(mac: str) -> bool:
    """True for randomized/private MACs (bit 1 of first octet set)."""
    try:
        first = int(normalize_mac(mac).split(":")[0], 16)
    except ValueError:
        return False
    return bool(first & 0x02)


def load_or_create_salt(path: Path) -> bytes:
    if path.exists():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    salt = secrets.token_bytes(32)
    path.write_bytes(salt)
    path.chmod(0o600)
    return salt


def hash_identifier(value: str, salt: bytes) -> str:
    return hashlib.sha256(salt + normalize_mac(value).encode()).hexdigest()[:16]
