"""Number formatting shared by the dashboard, the PDF and the explanations.

Numbers always use Western digits and a dot as decimal separator, in every language, so
values, IP addresses and commands stay readable and copyable (also in Arabic).
"""

from __future__ import annotations


def num(value: float | int | None, digits: int | None = None) -> str:
    """Compact number: 3 significant figures for small values, integers from 100 up."""
    if value is None:
        return "—"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    v = float(value)
    if digits is not None:
        return f"{v:.{digits}f}"
    if v.is_integer() and abs(v) < 1e6:
        return f"{v:.0f}"
    if abs(v) >= 100:
        return f"{v:.0f}"
    if abs(v) >= 10:
        return f"{v:.1f}"
    return f"{v:.2f}"
