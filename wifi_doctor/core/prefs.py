"""User preferences stored locally in ``data/preferences.json``.

Two kinds of values live here:

- UI preferences (theme), so the choice survives page navigation and restarts;
- *user-provided* facts the tool cannot measure read-only (router model, connection
  type, subscribed plan). Reports label them as "user-provided", never as measured.

No secrets are ever stored here: there is no field for passwords or credentials.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .config import data_dir

THEMES = ("dark", "light")
LANGS = ("fr", "en", "ar")
BACKENDS = ("auto", "deterministic", "ollama")
LEVELS = ("beginner", "technical")


@dataclass
class Preferences:
    theme: str = "dark"
    lang: str = "fr"
    detail_level: str = "beginner"
    router_model: str = ""
    router_model_source: str = ""   # where the user-provided model comes from (never "measured")
    connection_type: str = ""
    plan_down_mbps: float | None = None
    plan_up_mbps: float | None = None
    assistant_backend: str = "auto"  # auto = local Ollama model when available, else deterministic
    ollama_model: str = ""

    def network_profile(self) -> dict[str, str | float | None]:
        return {"router_model": self.router_model, "router_model_source": self.router_model_source,
                "connection_type": self.connection_type,
                "plan_down_mbps": self.plan_down_mbps, "plan_up_mbps": self.plan_up_mbps}


def prefs_path() -> Path:
    return data_dir() / "preferences.json"


def _clean(raw: dict) -> dict:
    known = {f.name for f in fields(Preferences)}
    out = {k: v for k, v in raw.items() if k in known}
    for k, allowed in (("theme", THEMES), ("lang", LANGS), ("assistant_backend", BACKENDS),
                       ("detail_level", LEVELS)):
        if k in out and out[k] not in allowed:
            out.pop(k)
    for k, size in (("router_model", 80), ("connection_type", 80), ("router_model_source", 200),
                    ("ollama_model", 80)):
        if k in out:
            out[k] = str(out[k] or "")[:size]
    for k in ("plan_down_mbps", "plan_up_mbps"):
        if k in out:
            try:
                v = float(out[k]) if out[k] not in (None, "") else None
                out[k] = v if v is None or 0 < v < 100_000 else None
            except (TypeError, ValueError):
                out[k] = None
    return out


def load_prefs() -> Preferences:
    try:
        raw = json.loads(prefs_path().read_text())
        return Preferences(**_clean(raw if isinstance(raw, dict) else {}))
    except (OSError, ValueError, TypeError):
        return Preferences()


def save_prefs(**changes) -> Preferences:
    """Merge ``changes`` into the stored preferences (atomic write) and return the result."""
    cur = asdict(load_prefs())
    cur.update(_clean(changes))
    prefs = Preferences(**cur)
    path = prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".prefs-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(asdict(prefs), f, indent=2)
    os.replace(tmp, path)
    return prefs
