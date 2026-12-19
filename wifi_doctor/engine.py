"""Orchestrates a diagnostic run: context discovery → modules → analysis."""

from __future__ import annotations

import logging
from typing import Callable, Iterable

from .analysis import analyze
from .core.config import Profile
from .core.models import RunResult, utcnow
from .core.runner import Runner
from .diagnostics import MODULE_ORDER, build_modules
from .diagnostics.base import unavailable_module
from .diagnostics.context import discover_context

log = logging.getLogger(__name__)


def run_diagnostics(runner: Runner, profile: Profile, salt: bytes, *, label: str = "baseline",
                    modules: Iterable[str] | None = None,
                    progress: Callable[[str, str], None] = lambda name, desc: None) -> RunResult:
    selected = list(modules) if modules else list(MODULE_ORDER)
    unknown = [m for m in selected if m not in MODULE_ORDER]
    if unknown:
        raise ValueError(f"unknown module(s): {', '.join(unknown)}; available: {', '.join(MODULE_ORDER)}")
    progress("context", "Discovering network context")
    ctx = discover_context(runner)
    run = RunResult(label=label, profile=profile.name, context=ctx)
    available = build_modules(salt)
    for name in MODULE_ORDER:
        if name not in selected:
            continue
        mod = available[name]
        progress(name, mod.description)
        try:
            run.modules[name] = mod.run(ctx, runner, profile)
        except Exception as e:  # one failing module must not abort the run
            log.exception("module %s crashed", name)
            run.modules[name] = unavailable_module(name, f"module crashed: {type(e).__name__}: {e}")
    run.issues = analyze(run)
    run.finished_at = utcnow()
    return run
