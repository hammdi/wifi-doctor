"""The only write actions the dashboard can trigger, all reusing existing engine code:

- run a diagnostic (same engine and read-only Runner as the CLI) and store it;
- import `wdutil info` text the user captured themselves (never runs sudo);
- save an experiment record.

None of these change any system or network setting.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Callable, Iterable

from ..collectors.wdutil import decode, sanitized_copy
from ..core.config import PROFILES, data_dir, db_path, reports_dir, salt_path
from ..core.models import NetworkContext, RunResult, utcnow
from ..core.privacy import load_or_create_salt
from ..core.runner import Runner
from ..diagnostics.privileged import import_wdutil
from ..engine import run_diagnostics
from ..reporting.markdown import render_report
from ..storage import Database

_LOCK = threading.Lock()
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")


class Busy(RuntimeError):
    """A diagnostic is already running (one at a time, to avoid tests disturbing each other)."""


def valid_label(label: str) -> bool:
    return bool(LABEL_RE.match(label or ""))


def is_running() -> bool:
    return _LOCK.locked()


def run_and_store(profile: str, label: str, modules: Iterable[str] | None,
                  progress: Callable[[str, str], None] = lambda n, d: None,
                  runner: Runner | None = None) -> tuple[int, Path]:
    if not valid_label(label):
        raise ValueError("label must be 1–40 characters: letters, digits, '.', '_' or '-'")
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    if not _LOCK.acquire(blocking=False):
        raise Busy("a diagnostic is already running")
    try:
        salt = load_or_create_salt(salt_path())
        run = run_diagnostics(runner or Runner(), PROFILES[profile], salt, label=label,
                              modules=list(modules) if modules else None, progress=progress)
        db = Database(db_path())
        try:
            run_id = db.save_run(run)
        finally:
            db.close()
        out = reports_dir()
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"diagnostic-run{run_id}-{run.started_at.astimezone().strftime('%Y%m%d-%H%M')}.md"
        path.write_text(render_report(run))
        return run_id, path
    finally:
        _LOCK.release()


def import_wdutil_text(text: str | bytes) -> tuple[int, RunResult]:
    """Import one `wdutil info` capture (dashboard and CLI). Returns (-1, run) if nothing is usable;
    ``run.modules["wifi_privileged"].facts["problem"]`` then says why."""
    text = decode(text)
    mod = import_wdutil(text, load_or_create_salt(salt_path()))
    run = RunResult(label="wdutil-import", profile="manual", context=NetworkContext(notes=["manual wdutil import"]),
                    modules={"wifi_privileged": mod}, finished_at=utcnow())
    if mod.errors:
        return -1, run
    db = Database(db_path())
    try:
        rid = db.save_run(run)
    finally:
        db.close()
    # The capture itself, minus every identifier, so a later parser can be checked against it.
    folder = data_dir() / "wdutil-captures"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"run-{rid}.txt"
    path.write_text(sanitized_copy(text), encoding="utf-8")
    path.chmod(0o600)
    return rid, run
