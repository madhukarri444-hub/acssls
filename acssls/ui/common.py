"""Shared Streamlit UI helpers, styling and state accessors."""
from __future__ import annotations

import html
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from .. import config
from ..analytics import has_station_data, x_axis_spec
from ..charts import PLOTLY_CONFIG
from ..database import Database

_CSS = """
<style>
:root {
  --ac-border: rgba(148,163,184,0.18);
  --ac-cyan: #38bdf8;
  --ac-amber: #f59e0b;
  --ac-green: #22c55e;
  --ac-red: #ef4444;
  --ac-muted: #94a3b8;
}
.ac-header { display:flex; justify-content:space-between; align-items:flex-start; gap:16px; padding: 2px 0 13px 0; border-bottom: 1px solid var(--ac-border); margin-bottom: 14px; flex-wrap: wrap; }
.ac-title { font-size: 1.62rem; font-weight: 700; letter-spacing: 0.01em; color: #f1f5f9; line-height: 1.2; }
.ac-sub { color: var(--ac-muted); font-size: 0.88rem; margin-top: 4px; max-width: 920px; line-height: 1.4; }
.ac-badges { display:flex; gap:8px; flex-wrap:wrap; padding-top: 4px; }
.ac-badge { display:inline-flex; align-items:center; gap:6px; padding: 3px 10px; border-radius: 999px; font-size: 0.69rem; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; border: 1px solid transparent; white-space: nowrap; }
.ac-badge.ac-info { background: rgba(56,189,248,0.12); color:#7dd3fc; border-color: rgba(56,189,248,0.35); }
.ac-badge.ac-ok { background: rgba(34,197,94,0.12); color:#86efac; border-color: rgba(34,197,94,0.35); }
.ac-badge.ac-warn { background: rgba(245,158,11,0.12); color:#fcd34d; border-color: rgba(245,158,11,0.4); }
.ac-badge.ac-err { background: rgba(239,68,68,0.12); color:#fca5a5; border-color: rgba(239,68,68,0.4); }
.ac-badge.ac-sim { background: rgba(245,158,11,0.18); color:#fbbf24; border-color: rgba(245,158,11,0.55); }
.ac-badge.ac-neutral { background: rgba(148,163,184,0.12); color:#cbd5e1; border-color: rgba(148,163,184,0.3); }
.ac-kpi { background: linear-gradient(180deg, rgba(17,28,46,0.95), rgba(13,22,38,0.95)); border: 1px solid var(--ac-border); border-radius: 10px; padding: 11px 13px; min-height: 90px; }
.ac-kpi-label { font-size: 0.69rem; text-transform: uppercase; letter-spacing: 0.07em; color: var(--ac-muted); font-weight: 600; }
.ac-kpi-value { font-size: 1.5rem; font-weight: 700; color:#f8fafc; margin-top: 5px; line-height: 1.15; font-variant-numeric: tabular-nums; }
.ac-kpi-unit { font-size: 0.82rem; color:#94a3b8; font-weight: 500; margin-left: 4px; }
.ac-kpi-sub { font-size: 0.72rem; color: var(--ac-muted); margin-top: 5px; line-height: 1.35; }
.ac-kpi.ok { border-left: 3px solid var(--ac-green); }
.ac-kpi.warn { border-left: 3px solid var(--ac-amber); }
.ac-kpi.err { border-left: 3px solid var(--ac-red); }
.ac-kpi.info { border-left: 3px solid var(--ac-cyan); }
.ac-section { font-size: 1.0rem; font-weight: 700; color:#e2e8f0; margin: 8px 0 2px 0; letter-spacing: 0.01em; }
.ac-caption { font-size: 0.8rem; color: var(--ac-muted); margin-bottom: 8px; line-height: 1.4; }
.ac-banner { border-radius: 8px; padding: 9px 12px; font-size: 0.82rem; margin: 6px 0 12px 0; border: 1px solid; line-height: 1.45; }
.ac-banner.sim { background: rgba(245,158,11,0.10); border-color: rgba(245,158,11,0.45); color:#fde68a; }
.ac-banner.info { background: rgba(56,189,248,0.08); border-color: rgba(56,189,248,0.3); color:#bae6fd; }
.ac-banner.warn { background: rgba(245,158,11,0.08); border-color: rgba(245,158,11,0.35); color:#fde68a; }
.ac-status-tile { display:flex; align-items:center; justify-content:space-between; gap:10px; background: rgba(17,28,46,0.8); border:1px solid var(--ac-border); border-radius: 9px; padding: 8px 11px; height: 100%; }
.ac-status-name { font-size: 0.8rem; font-weight: 600; color:#e2e8f0; }
.ac-status-state { font-size: 0.73rem; color: var(--ac-muted); display:flex; align-items:center; gap:6px; text-align:right; }
.ac-dot { width: 8px; height: 8px; border-radius: 50%; display:inline-block; flex: 0 0 auto; }
.ac-dot.ok { background: var(--ac-green); box-shadow: 0 0 6px rgba(34,197,94,0.7); }
.ac-dot.warn { background: var(--ac-amber); }
.ac-dot.err { background: var(--ac-red); }
.ac-dot.off { background: #64748b; }
.ac-brand { font-size: 1.36rem; font-weight: 800; letter-spacing: 0.05em; color: #f8fafc; }
.ac-brand span { color: var(--ac-cyan); }
.ac-brand-sub { font-size: 0.69rem; color: var(--ac-muted); letter-spacing: 0.03em; margin-top: 2px; line-height: 1.35; }
.ac-side-label { font-size: 0.66rem; font-weight: 700; letter-spacing: 0.1em; color:#64748b; text-transform: uppercase; margin: 10px 0 4px 0; }
.ac-side-divider { height:1px; background: var(--ac-border); margin: 12px 0 4px 0; }
.ac-pipe { display:flex; flex-wrap:wrap; align-items:center; gap:7px; margin: 8px 0; }
.ac-pipe-box { background: rgba(17,28,46,0.9); border:1px solid var(--ac-border); border-radius: 7px; padding: 6px 10px; font-size: 0.72rem; color:#cbd5e1; text-align:center; line-height:1.25; }
.ac-pipe-box b { display:block; color:#f1f5f9; font-size: 0.74rem; }
.ac-pipe-arrow { color: #38bdf8; font-weight: 700; }
.ac-foot { font-size: 0.68rem; color:#64748b; line-height:1.45; }
div[data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; }
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


# ----------------------------------------------------------------- formatting
def fmt(value: Any, digits: int = 2, unit: str = "", dash: str = "-", scale: float = 1.0) -> str:
    if value is None:
        return dash
    try:
        v = float(value)
    except (TypeError, ValueError):
        return dash
    if not math.isfinite(v):
        return dash
    return f"{v * scale:.{digits}f}{unit}"


def badge(text: str, kind: str = "info") -> str:
    return f'<span class="ac-badge ac-{kind}">{html.escape(str(text))}</span>'


def kpi_card(label: str, value: Any, unit: str = "", sub: str = "", tone: str = "default") -> str:
    tone_cls = tone if tone in {"ok", "warn", "err", "info"} else ""
    unit_html = f'<span class="ac-kpi-unit">{html.escape(unit)}</span>' if unit else ""
    sub_html = f'<div class="ac-kpi-sub">{html.escape(sub)}</div>' if sub else ""
    return (
        f'<div class="ac-kpi {tone_cls}">'
        f'<div class="ac-kpi-label">{html.escape(str(label))}</div>'
        f'<div class="ac-kpi-value">{html.escape(str(value))}{unit_html}</div>'
        f'{sub_html}</div>'
    )


def render_kpis(cards: list[dict[str, Any]], per_row: int = 4) -> None:
    if not cards:
        return
    per_row = max(1, int(per_row))
    for start in range(0, len(cards), per_row):
        chunk = cards[start : start + per_row]
        cols = st.columns(len(chunk))
        for col, card in zip(cols, chunk):
            with col:
                st.markdown(
                    kpi_card(
                        label=card.get("label", ""),
                        value=card.get("value", "-"),
                        unit=card.get("unit", ""),
                        sub=card.get("sub", ""),
                        tone=card.get("tone", "default"),
                    ),
                    unsafe_allow_html=True,
                )


def page_header(title: str, subtitle: str = "", badges: list[tuple[str, str]] | None = None) -> None:
    badges_html = "".join(badge(text, kind) for text, kind in (badges or []))
    st.markdown(
        f'<div class="ac-header"><div><div class="ac-title">{html.escape(title)}</div>'
        f'<div class="ac-sub">{html.escape(subtitle)}</div></div>'
        f'<div class="ac-badges">{badges_html}</div></div>',
        unsafe_allow_html=True,
    )


def section(title: str, caption: str | None = None) -> None:
    st.markdown(f'<div class="ac-section">{html.escape(title)}</div>', unsafe_allow_html=True)
    if caption:
        st.markdown(f'<div class="ac-caption">{caption}</div>', unsafe_allow_html=True)


def banner(text: str, kind: str = "info") -> None:
    st.markdown(f'<div class="ac-banner {kind}">{text}</div>', unsafe_allow_html=True)


def status_tile_html(name: str, state: str, detail: str = "", state_text: str | None = None) -> str:
    dot = {"ok": "ok", "warn": "warn", "err": "err"}.get(state, "off")
    if state_text is None:
        state_text = {"ok": "Online", "warn": "Warning", "err": "Offline"}.get(state, "Inactive")
    detail_html = f"<br>{html.escape(detail)}" if detail else ""
    return (
        f'<div class="ac-status-tile"><div class="ac-status-name">{html.escape(name)}</div>'
        f'<div class="ac-status-state"><span class="ac-dot {dot}"></span><span>{html.escape(state_text)}{detail_html}</span></div></div>'
    )


# --------------------------------------------------------------------- state
def set_active_survey(survey_id: str) -> None:
    st.session_state["active_survey_id"] = survey_id
    # Applied by the sidebar before the selectbox is instantiated on the next run.
    st.session_state["_pending_survey_select"] = survey_id


def get_active_survey(db: Database) -> dict[str, Any] | None:
    sid = st.session_state.get("active_survey_id")
    survey = db.get_survey(sid) if sid else None
    if survey is None:
        sid = db.default_survey_id()
        if sid:
            st.session_state["active_survey_id"] = sid
            survey = db.get_survey(sid)
    return survey


def load_active_data(db: Database) -> tuple[dict[str, Any] | None, pd.DataFrame | None, pd.DataFrame | None]:
    survey = get_active_survey(db)
    if survey is None:
        st.info("No survey selected. Open **Survey Management** to create a survey or generate the simulated sample dataset.")
        return None, None, None
    raw_df = db.fetch_raw_df(survey["survey_id"])
    proc_df = db.fetch_processed_df(survey["survey_id"])
    return survey, raw_df, proc_df


def survey_badges(survey: dict[str, Any] | None) -> list[tuple[str, str]]:
    if survey is None:
        return []
    badges: list[tuple[str, str]] = []
    status = str(survey.get("status") or "")
    kind = {"running": "info", "paused": "warn", "completed": "ok", "planned": "neutral"}.get(status, "neutral")
    badges.append((status.upper(), kind))
    if survey.get("is_simulated"):
        badges.append(("SIMULATED DATA", "sim"))
    else:
        badges.append(("NON-SIMULATED", "neutral"))
    return badges


def set_flash(kind: str, message: str) -> None:
    st.session_state["_ac_flash"] = (kind, message)


def show_flash() -> None:
    item = st.session_state.pop("_ac_flash", None)
    if not item:
        return
    kind, message = item
    if kind == "success":
        st.success(message)
    elif kind == "warning":
        st.warning(message)
    elif kind == "error":
        st.error(message)
    else:
        st.info(message)


# --------------------------------------------------------------------- charts
def show_plot(fig: Any, key: str | None = None) -> None:
    if fig is None:
        st.info("No data available for this chart yet.")
        return
    kwargs: dict[str, Any] = {"width": "stretch", "config": PLOTLY_CONFIG}
    if key:
        kwargs["key"] = key
    st.plotly_chart(fig, **kwargs)


def df_table(df: pd.DataFrame, **kwargs: Any) -> None:
    if df is None or len(df) == 0:
        st.caption("No rows to display.")
        return
    st.dataframe(df, width="stretch", hide_index=True, **kwargs)


# ------------------------------------------------------------- axis controls
def x_axis_control(df: pd.DataFrame | None, key: str, default: str = "auto") -> str:
    """Render an x-axis selector and return 'time' or 'station'."""
    station_ok = has_station_data(df)
    modes = ["time"] + (["station"] if station_ok else [])
    if default == "station" and station_ok:
        preferred = "station"
    elif default == "time":
        preferred = "time"
    else:
        preferred = "station" if station_ok else "time"
    if st.session_state.get(key) not in modes:
        st.session_state[key] = preferred
    labels = {"time": "Elapsed survey time (s)", "station": "Survey station (m, manual marks)"}
    return st.selectbox(
        "Horizontal axis",
        options=modes,
        format_func=lambda m: labels[m],
        key=key,
        help="Station axis uses independently measured manual station marks (linear interpolation between marks, no extrapolation). Time axis is always available.",
    )


def x_axis_labels(df: pd.DataFrame | None, mode: str) -> tuple[str, str]:
    col, title, _ = x_axis_spec(df, mode)
    return col, title


# --------------------------------------------------------------- notices
def simulated_notice(survey: dict[str, Any] | None) -> None:
    if survey is not None and survey.get("is_simulated"):
        banner(
            "<b>SIMULATED DATA.</b> This survey was generated by the built-in simulator for software development and "
            "demonstration. It does not represent real field measurements.",
            "sim",
        )


def limitations_expander() -> None:
    with st.expander("Assumptions, equations and limitations"):
        st.markdown(
            "- **TOF400F:** corrected distance $D_{TOF,c} = (D_{mm}/1000)\\,a_T + b_T$.\n"
            "- **HC-SR04:** $D_U = t \\cdot v_s / 2$ with $v_s = 331.3 + 0.606\\,T$. "
            "$T$ is a configurable reference temperature assumption because no temperature sensor is installed.\n"
            "- **MPU6050:** bias-corrected accelerometer gives static pitch/roll; a complementary filter "
            "$\\theta_t = \\alpha(\\theta_{t-1} + \\omega\\,\\Delta t) + (1-\\alpha)\\theta_{acc}$ (default $\\alpha=0.98$) "
            "combines gyro and accelerometer. Pitch rate uses gyro Y, roll rate uses gyro X (documented convention).\n"
            "- **Tilt correction:** $D_{vertical} = D \\cos(\\text{pitch}) \\cos(\\text{roll})$, using body angles plus mounting offsets.\n"
            "- **Sensor comparison:** $E = D_{U,c} - D_{TOF,c}$; percentage relative to TOF with zero-denominator protection.\n"
            "- **Ground elevation:** $Z_{ground} = Z_{sensor} - D_{vertical}$ only when $Z_{sensor}$ is independently known; "
            "otherwise the result is a **relative ground-clearance profile**.\n\n"
            f"**Limitations:** {config.DISCLAIMER}"
        )


def parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def architecture_svg_data_uri() -> str | None:
    svg_path = config.BASE_DIR / "docs" / "architecture_diagram.svg"
    if not svg_path.exists():
        return None
    import base64

    data = base64.b64encode(svg_path.read_bytes()).decode("ascii")
    return f"data:image/svg+xml;base64,{data}"
