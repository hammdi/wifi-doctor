"""Colour tokens shared by the dashboard (light and dark) and the PDF report (always light).

Chart series use the validated categorical palette (fixed order, separate light and
dark steps; CVD ΔE ≥ 12.6 for the first three slots in both modes). UI tokens were
checked for WCAG contrast: body and muted text ≥ 4.5:1 on their surfaces.
"""

from __future__ import annotations

SERIES = {
    "light": ["#257de0", "#f47230", "#00b894", "#f2a600"],
    "dark": ["#338ced", "#e76624", "#00a888", "#d28e05"],
}

# Status colours are reserved for state (good / warning / serious / critical), never for series.
STATUS = {
    "light": {"good": "#16803c", "warning": "#a15c00", "serious": "#c2410c", "critical": "#c62828",
              "neutral": "#5b6475", "info": "#1d5fd0"},
    "dark": {"good": "#34d27b", "warning": "#f5b83d", "serious": "#fb8a4c", "critical": "#ff6b6b",
             "neutral": "#9aa3b5", "info": "#6aa8ff"},
}

TOKENS = {
    "light": {
        "bg": "#f4f6fa", "surface": "#ffffff", "surface2": "#eef2f8", "border": "#dbe1ec",
        "text": "#141a26", "muted": "#566074", "accent": "#0b6f95", "accent_text": "#ffffff",
        "accent2": "#6247c9", "grid": "#e3e8f0", "reference": "#8a93a6", "sidebar": "#ffffff",
        "shadow": "0 1px 2px rgba(20,26,38,.06), 0 4px 14px rgba(20,26,38,.05)",
    },
    "dark": {
        "bg": "#0c0f16", "surface": "#141922", "surface2": "#1a2030", "border": "#262e40",
        "text": "#e8ebf2", "muted": "#a0a9bb", "accent": "#22c3e6", "accent_text": "#06202a",
        "accent2": "#9b7bff", "grid": "#232a3a", "reference": "#7d879b", "sidebar": "#10141c",
        "shadow": "0 1px 2px rgba(0,0,0,.4), 0 8px 24px rgba(0,0,0,.25)",
    },
}


def mode_name(dark: bool) -> str:
    return "dark" if dark else "light"


def _lum(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(fg: str, bg: str) -> float:
    a, b = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)
