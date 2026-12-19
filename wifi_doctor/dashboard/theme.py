"""Dark / light theme for the dashboard.

The preference lives in ``data/preferences.json`` (``core.prefs``), so it survives page
navigation, new browser tabs and application restarts. ``apply()`` pushes the matching
Streamlit theme (base, colours, sidebar) and the design-token CSS; every colour used by
the UI and the charts comes from ``core.palette`` for the active mode, so nothing is
hard-coded for one theme only.
"""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st
from streamlit import config as _st_config

from ..core.palette import SERIES, STATUS, TOKENS
from ..core.prefs import load_prefs, save_prefs

TOGGLE_KEY = "theme_dark_toggle"


# --- mode ---------------------------------------------------------------------------------

def mode() -> str:
    """Active theme: the stored preference (single source of truth for every tab/session)."""
    return load_prefs().theme


def is_dark() -> bool:
    return mode() == "dark"


def set_mode(new: str) -> None:
    save_prefs(theme=new)


def tokens(m: str | None = None) -> dict[str, str]:
    return TOKENS[m or mode()]


def status_color(kind: str, m: str | None = None) -> str:
    return STATUS[m or mode()][kind]


def series(i: int, m: str | None = None) -> str:
    pal = SERIES[m or mode()]
    return pal[i % len(pal)]


def surface(m: str | None = None) -> str:
    return tokens(m)["surface"]


# Backwards-compatible names used by the pages
SERIES_LIGHT, SERIES_DARK = SERIES["light"], SERIES["dark"]
REFERENCE_LINE = TOKENS["light"]["reference"]


# --- Streamlit theme + CSS ---------------------------------------------------------------------

def streamlit_options(m: str) -> dict[str, object]:
    t = TOKENS[m]
    return {
        "theme.base": m, "theme.primaryColor": t["accent"], "theme.backgroundColor": t["bg"],
        "theme.secondaryBackgroundColor": t["surface2"], "theme.textColor": t["text"],
        "theme.borderColor": t["border"], "theme.linkColor": t["accent"], "theme.baseRadius": "0.65rem",
        "theme.chartCategoricalColors": list(SERIES[m]), "theme.dataframeHeaderBackgroundColor": t["surface2"],
        "theme.sidebar.backgroundColor": t["sidebar"], "theme.sidebar.secondaryBackgroundColor": t["surface2"],
        "theme.sidebar.textColor": t["text"], "theme.sidebar.borderColor": t["border"],
    }


def _sync_streamlit_theme(m: str) -> bool:
    """Set Streamlit's theme options for mode ``m``; True if anything changed (needs one rerun)."""
    changed = False
    for key, value in streamlit_options(m).items():
        try:
            if _st_config.get_option(key) != value:
                _st_config.set_option(key, value)
                changed = True
        except Exception:  # option unknown in this Streamlit version: CSS still covers it
            continue
    return changed


def css(m: str) -> str:
    t = TOKENS[m]
    s = STATUS[m]
    v = "\n".join(f"  --wd-{k.replace('_', '-')}: {val};" for k, val in t.items())
    v += "\n" + "\n".join(f"  --wd-status-{k}: {val};" for k, val in s.items())
    return f"""<style>
:root {{
{v}
}}
.stApp {{ background: var(--wd-bg); }}
.block-container {{ padding-top: 2.2rem; max-width: 1320px; }}
h1, h2, h3 {{ letter-spacing: -0.015em; }}
h1 {{ font-weight: 680 !important; }}
[data-testid="stSidebar"] {{ background: var(--wd-sidebar); border-right: 1px solid var(--wd-border); }}
[data-testid="stSidebarNavLink"][aria-current="page"], [data-testid="stSidebarNavLink"]:hover {{
  background: color-mix(in srgb, var(--wd-accent) 14%, transparent); }}
[data-testid="stMetric"] {{ background: var(--wd-surface); border-radius: 14px; box-shadow: var(--wd-shadow); }}
[data-testid="stMetricLabel"] p {{ color: var(--wd-muted); font-size: .82rem; }}
[data-testid="stMetricValue"] {{ font-weight: 640; letter-spacing: -0.02em; }}
[data-testid="stExpander"] details {{ background: var(--wd-surface); border-color: var(--wd-border);
  border-radius: 12px; }}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {{ border-radius: 14px; }}
[data-testid="stPlotlyChart"] {{ background: var(--wd-surface); border: 1px solid var(--wd-border);
  border-radius: 14px; padding: 6px 6px 0 6px; box-shadow: var(--wd-shadow); }}
[data-testid="stDataFrame"] {{ border-radius: 12px; }}
.wd-sub {{ color: var(--wd-muted); font-size: .92rem; margin: -0.4rem 0 0.9rem 0; }}
.wd-chips {{ display: flex; gap: .45rem; flex-wrap: wrap; justify-content: flex-end; padding-top: .9rem; }}
.wd-chip {{ display: inline-flex; align-items: center; gap: .35rem; padding: .22rem .65rem; border-radius: 999px;
  border: 1px solid var(--wd-border); background: var(--wd-surface); color: var(--wd-text); font-size: .78rem;
  white-space: nowrap; }}
.wd-dot {{ width: .5rem; height: .5rem; border-radius: 50%; display: inline-block; }}
.wd-card {{ background: var(--wd-surface); border: 1px solid var(--wd-border); border-radius: 14px;
  padding: .9rem 1rem; box-shadow: var(--wd-shadow); margin-bottom: .6rem; }}
.wd-card h4 {{ margin: 0 0 .25rem 0; font-size: .98rem; }}
.wd-card p {{ margin: .15rem 0; color: var(--wd-text); font-size: .88rem; }}
.wd-card .wd-meta {{ color: var(--wd-muted); font-size: .78rem; }}
.wd-tag {{ display: inline-block; padding: .05rem .5rem; border-radius: 6px; font-size: .74rem; font-weight: 600;
  border: 1px solid currentColor; }}
.wd-brand {{ display: flex; align-items: center; gap: .7rem; padding: .2rem 0 .6rem 0; }}
.wd-brand-mark {{ width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center;
  background: linear-gradient(135deg, var(--wd-accent), var(--wd-accent2)); color: #ffffff; }}
.wd-brand-name {{ font-weight: 700; font-size: 1.05rem; color: var(--wd-text); line-height: 1.1; }}
.wd-brand-tag {{ color: var(--wd-muted); font-size: .76rem; }}
.wd-ro {{ border: 1px solid color-mix(in srgb, var(--wd-accent) 45%, var(--wd-border)); border-radius: 14px;
  padding: .75rem .85rem; background: color-mix(in srgb, var(--wd-accent) 9%, var(--wd-surface));
  box-shadow: 0 0 22px color-mix(in srgb, var(--wd-accent) 16%, transparent); margin-top: .4rem; }}
.wd-ro b {{ color: var(--wd-text); font-size: .88rem; }}
.wd-ro span {{ color: var(--wd-muted); font-size: .76rem; display: block; }}
.wd-legend {{ display: flex; gap: 1rem; justify-content: center; font-size: .82rem; color: var(--wd-text); }}
</style>"""


RTL_CSS = """<style>
html[lang], .stApp, [data-testid="stSidebar"], [data-testid="stMain"] { direction: rtl; }
.stApp p, .stApp li, .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp label, .stApp caption,
[data-testid="stCaptionContainer"], [data-testid="stMarkdownContainer"] { text-align: right; }
.stApp, .stApp p, .stApp li { font-family: "SF Arabic", "Geeza Pro", "Noto Sans Arabic", "Source Sans Pro", sans-serif;
  line-height: 1.75; }
[data-testid="stSidebar"] { border-right: none; border-left: 1px solid var(--wd-border); }
.wd-chips { justify-content: flex-start; }
.wd-card, .wd-ro { text-align: right; }
[data-testid="stMarkdownContainer"] ul, [data-testid="stMarkdownContainer"] ol { padding-right: 1.4em; padding-left: 0; }
code, pre, .stCode, [data-testid="stCode"], .js-plotly-plot, [data-testid="stMetricValue"] { direction: ltr;
  unicode-bidi: isolate; }
[data-testid="stMetricValue"] { text-align: right; }
[data-testid="stExpander"] summary { flex-direction: row-reverse; justify-content: flex-end; gap: .4rem; }
</style>"""

TABLE_CSS = """<style>
.wd-table-wrap { overflow-x: auto; border: 1px solid var(--wd-border); border-radius: 12px; margin-bottom: .6rem; }
table.wd-table { width: 100%; border-collapse: collapse; font-size: .86rem; color: var(--wd-text); }
table.wd-table th { background: var(--wd-surface2); text-align: start; padding: .45rem .6rem; font-weight: 600;
  border-bottom: 1px solid var(--wd-border); }
table.wd-table td { padding: .4rem .6rem; border-bottom: 1px solid var(--wd-border); text-align: start; }
table.wd-table tr:nth-child(even) td { background: color-mix(in srgb, var(--wd-surface2) 45%, transparent); }
</style>"""


def apply(rtl: bool = False) -> str:
    """Apply the stored theme (and the right-to-left layout for Arabic) to this run. Returns the mode."""
    m = mode()
    st.session_state[TOGGLE_KEY] = m == "dark"
    if _sync_streamlit_theme(m):
        st.rerun()
    st.markdown(css(m), unsafe_allow_html=True)
    st.markdown(TABLE_CSS, unsafe_allow_html=True)
    if rtl:
        st.markdown(RTL_CSS, unsafe_allow_html=True)
    return m


def on_toggle() -> None:
    set_mode("dark" if st.session_state.get(TOGGLE_KEY) else "light")


# --- charts --------------------------------------------------------------------------------------

def style(fig: go.Figure, *, y_title: str = "", x_title: str = "", height: int = 320,
          legend: bool | None = None, m: str | None = None) -> go.Figure:
    """Explicit, theme-aware Plotly styling (used with ``theme=None`` so it renders identically)."""
    m = m or mode()
    t = TOKENS[m]
    n_named = sum(1 for tr in fig.data if getattr(tr, "name", None))
    show_legend = (n_named >= 2) if legend is None else legend
    fig.update_layout(
        template="plotly_dark" if m == "dark" else "plotly_white",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=t["text"], size=12), colorway=list(SERIES[m]),
        height=height, margin=dict(l=8, r=8, t=36 if show_legend else 12, b=8),
        showlegend=show_legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, title_text="",
                    font=dict(color=t["text"])),
        hovermode="closest", barcornerradius=4, bargap=0.25, bargroupgap=0.08,
        hoverlabel=dict(bgcolor=t["surface"], bordercolor=t["border"], font=dict(color=t["text"])),
        xaxis_title=x_title or None, yaxis_title=y_title or None,
    )
    fig.update_xaxes(showgrid=False, automargin=True, linecolor=t["border"], tickfont=dict(color=t["muted"]),
                     title_font=dict(color=t["muted"]))
    fig.update_yaxes(zeroline=False, automargin=True, gridcolor=t["grid"], linecolor=t["border"], tickfont=dict(color=t["muted"]),
                     title_font=dict(color=t["muted"]))
    for tr in fig.data:
        if tr.type == "scatter":
            mode_ = tr.mode or "lines"
            if "lines" in mode_:
                tr.line.width = 2
            if "markers" in mode_:
                tr.marker.size = 8
                tr.marker.line = dict(width=2, color=t["surface"])
        elif tr.type == "bar":
            tr.marker.line = dict(width=2, color=t["surface"])
    return fig


def reference_line(fig: go.Figure, y: float, label: str, m: str | None = None) -> None:
    t = TOKENS[m or mode()]
    fig.add_hline(y=y, line_dash="dot", line_color=t["reference"], line_width=1.2,
                  annotation_text=label, annotation_position="bottom right", annotation_xshift=-8,
                  annotation_font=dict(color=t["muted"], size=11))
