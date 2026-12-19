"""Centralised translations (French default, English, Arabic).

All user-facing text of the dashboard, the PDF report, explanations, recommendations
and the assistant comes from ``locales/<lang>/*.json``: flat ``key -> text`` maps with
``{placeholder}`` parameters. Every language has exactly the same keys and the same
placeholders (checked by tests), so the interface never mixes languages.

Numbers, IP addresses, units and command syntax are passed as parameters and stay in
Western digits/Latin script in every language, so they remain readable and copyable.
"""

from __future__ import annotations

import json
import re
import string
from functools import lru_cache
from pathlib import Path
from typing import Any

LANGS = ("fr", "en", "ar")
DEFAULT_LANG = "fr"
RTL = {"ar"}
NAMES = {"fr": "Français", "en": "English", "ar": "العربية"}
LOCALES = Path(__file__).resolve().parent / "locales"

_state = {"lang": DEFAULT_LANG}

# Unicode directional isolates (LRI … PDI). In a right-to-left language a value such as
# "-3.13 Mbps" or "1.1.1.1" is wrapped so the browser keeps it as one left-to-right unit
# (otherwise the minus sign or the unit jumps to the wrong side). The PDF runs its own
# bidi layout and strips them (see ``strip_isolates``).
LRI, PDI = "\u2066", "\u2069"
_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_LTR_VALUE = re.compile(r"[0-9A-Za-z]")


def isolate(value: Any) -> Any:
    """Wrap a Latin/numeric value in an LTR isolate; Arabic text and non-text are left alone."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return value
    text = str(value)
    if not text or LRI in text or _ARABIC.search(text) or not _LTR_VALUE.search(text):
        return value
    return f"{LRI}{text}{PDI}"


_ISOLATES = re.compile("[\u2066-\u2069]")  # LRI, RLI, FSI, PDI


def strip_isolates(text: str | None) -> str:
    """Remove directional *isolates* only, for code that runs its own bidi layout (the PDF).

    Joiners (ZWJ/ZWNJ) and marks (LRM/RLM) change the shape or the order of Arabic text and
    are kept. ``None`` gives an empty string."""
    return _ISOLATES.sub("", text) if text else ""


class _Safe(dict):
    def __missing__(self, key: str) -> str:  # a missing parameter never crashes the UI
        return "{" + key + "}"


@lru_cache(maxsize=None)
def catalog(lang: str) -> dict[str, str]:
    """All keys of one language, merged from ``locales/<lang>/*.json`` (keys must be unique)."""
    out: dict[str, str] = {}
    for path in sorted((LOCALES / lang).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path} must contain a JSON object")
        dup = set(out) & set(data)
        if dup:
            raise ValueError(f"duplicate keys in {path}: {sorted(dup)[:5]}")
        out.update(data)
    return out


def normalize(lang: str | None) -> str:
    """Map ``fr``, ``ar-EG``, ``en_GB`` … to a supported language; anything else to the default."""
    base = str(lang or "").replace("_", "-").split("-")[0].lower()
    return base if base in LANGS else DEFAULT_LANG


def set_lang(lang: str | None) -> str:
    _state["lang"] = normalize(lang)
    return _state["lang"]


def get_lang() -> str:
    return _state["lang"]


def is_rtl(lang: str | None = None) -> bool:
    return normalize(lang or get_lang()) in RTL


def has(key: str, lang: str | None = None) -> bool:
    return key in catalog(normalize(lang or get_lang()))


def t(key: str, lang: str | None = None, /, **params: Any) -> str:
    """Translate ``key`` into ``lang`` (default: the active language) and fill ``{params}``.

    A key missing from a non-English catalogue falls back to English and then to the key
    itself; the completeness tests make sure that never happens in a release.
    """
    lang = normalize(lang or get_lang())
    text = catalog(lang).get(key)
    if text is None:
        text = catalog("en").get(key, key)
    if not params:
        return text
    if lang in RTL:
        params = {k: isolate(v) for k, v in params.items()}
    return string.Formatter().vformat(text, (), _Safe(params))


class Translator:
    """Bound translator for code that renders one language (e.g. a PDF)."""

    def __init__(self, lang: str | None):
        self.lang = normalize(lang)

    def __call__(self, key: str, **params: Any) -> str:
        return t(key, self.lang, **params)

    @property
    def rtl(self) -> bool:
        return self.lang in RTL


_FIELD = re.compile(r"{([a-zA-Z_][a-zA-Z0-9_]*)}")


def placeholders(text: str) -> set[str]:
    return set(_FIELD.findall(text))


def keys(prefix: str, lang: str = "en") -> list[str]:
    return sorted(k for k in catalog(lang) if k.startswith(prefix))
