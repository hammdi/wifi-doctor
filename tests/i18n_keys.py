"""Static extraction of translation keys used in the code (shared by tests and tooling)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "wifi_doctor"
# t("key"...), self.t("key"), tr("key"), x.t("key"), Note("key"), status keys "opt.st.x" etc.
CALL = re.compile(r"""(?:\bt|\.t|\btr|\bself\.tr|Note|_t)\(\s*["']([a-z][a-z0-9_]*(?:\.[A-Za-z0-9_]+)+)["']""")
LITERAL = re.compile(r"""["']((?:opt\.st|env|cav|road|health|dq|reason|km|area|as|asp)\.[a-z0-9_.]+)["']""")
FSTRING = re.compile(r"""f["']([a-z][a-z0-9_]*\.[^"']*\{[^"']*)["']""")


def static_keys() -> set[str]:
    keys: set[str] = set()
    for path in ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        keys.update(CALL.findall(text))
        keys.update(k for k in LITERAL.findall(text) if not k.endswith("."))
    return keys


def dynamic_patterns() -> set[str]:
    pats: set[str] = set()
    for path in ROOT.rglob("*.py"):
        pats.update(FSTRING.findall(path.read_text(encoding="utf-8")))
    return pats
