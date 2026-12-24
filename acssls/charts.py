"""Interactive Plotly chart builders with a consistent industrial dark theme."""
from __future__ import annotations

from typing import Iterable, Mapping

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from . import config
from .analytics import x_axis_spec
from .processing import parse_flags

COLORS = {
    "tof": "#38bdf8",
    "ultrasonic": "#f59e0b",
    "pitch": "#34d399",
    "roll": "#f472b6",
    "x": "#38bdf8",
    "y": "#34d399",
    "z": "#f59e0b",
    "diff": "#ef4444",
    "accent": "#a78bfa",
    "muted": "#94a3b8",
    "threshold": "#f87171",
    "valid": "#22c55e",
    "warning": "#f59e0b",
    "invalid": "#ef4444",
    "missing": "#64748b",
    "raw": "#94a3b8",
    "filtered": "#38bdf8",
}

PLOTLY_CONFIG = {
    "displaylogo": False,
    "responsive": True,
    "toImageButtonOptions": {"format": "png", "scale": 2},
}


def _style(fig: go.Figure, title: str, x_title: str, y_title: str, *, height: int = 360, legend: bool = True) -> go.Figure:
    fig.update_layout(
        title={"text": title, "font": {"size": 15, "color": "#e6edf7"}, "x": 0.01, "xanchor": "left"},
        xaxis_title=x_title,
        yaxis_title=y_title,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(10,18,32,0.35)",
        font={"family": "Segoe UI, Roboto, Arial, sans-serif", "color": "#cbd5e1", "size": 12},
        margin={"l": 62, "r": 24, "t": 54, "b": 52},
        height=height,
        hovermode="x unified",
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0, "bgcolor": "rgba(0,0,0,0)"},
        xaxis={"gridcolor": "rgba(148,163,184,0.14)", "linecolor": "rgba(148,163,184,0.35)", "zeroline": False},
        yaxis={"gridcolor": "rgba(148,163,184,0.14)", "linecolor": "rgba(148,163,184,0.35)", "zeroline": False},
    )
    fig.update_xaxes(rangeslider_visible=False)
    if not legend:
        fig.update_layout(showlegend=False)
    return fig


def _xy(df: pd.DataFrame | None, x_col: str, y_col: str) -> tuple[np.ndarray, np.ndarray]:
    if df is None or len(df) == 0 or x_col not in df.columns or y_col not in df.columns:
        return np.array([]), np.array([])
    x = pd.to_numeric(df[x_col], errors="coerce")
    y = pd.to_numeric(df[y_col], errors="coerce")
    mask = x.notna() & y.notna()
    return x[mask].to_numpy(dtype=float), y[mask].to_numpy(dtype=float)


def _line(
    fig: go.Figure,
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    name: str,
    color: str,
    *,
    unit: str = "",
    width: float = 2.0,
    dash: str | None = None,
    decimals: int = 3,
    mode: str = "lines",
) -> None:
    x, y = _xy(df, x_col, y_col)
    if len(x) == 0:
        return
    fig.add_trace(
        go.Scatter(
            x=x,
            y=y,
            mode=mode,
            name=name,
            line={"color": color, "width": width, "dash": dash or "solid"},
            connectgaps=False,
            hovertemplate=f"x: %{{x:.2f}}<br>{name}: %{{y:.{decimals}f}}{unit}<extra></extra>",
        )
    )


def single_series_chart(
    df: pd.DataFrame, x_col: str, x_title: str, y_col: str, name: str, color: str, title: str, y_title: str, *, unit: str = " m", decimals: int = 3
) -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, y_col, name, color, unit=unit, decimals=decimals)
    return _style(fig, title, x_title, y_title)


def distance_chart(df: pd.DataFrame, x_col: str, x_title: str, title: str = "Corrected ground distance - TOF400F vs HC-SR04") -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, "tof_corrected_m", "TOF400F corrected", COLORS["tof"], unit=" m")
    _line(fig, df, x_col, "ultrasonic_corrected_m", "HC-SR04 corrected", COLORS["ultrasonic"], unit=" m")
    return _style(fig, title, x_title, "Ground distance to sensor (m)")


def disagreement_chart(df: pd.DataFrame, x_col: str, x_title: str, threshold_m: float = config.DISAGREEMENT_WARN_M) -> go.Figure:
    fig = go.Figure()
    if df is not None and len(df) and "sensor_abs_diff_m" in df.columns:
        x = pd.to_numeric(df[x_col], errors="coerce")
        y_mm = pd.to_numeric(df["sensor_abs_diff_m"], errors="coerce") * 1000.0
        mask = x.notna() & y_mm.notna()
        if mask.any():
            fig.add_trace(
                go.Scatter(
                    x=x[mask],
                    y=y_mm[mask],
                    mode="lines+markers",
                    name="|Ultrasonic - TOF|",
                    line={"color": COLORS["diff"], "width": 2},
                    marker={"size": 4},
                    connectgaps=False,
                    hovertemplate="x: %{x:.2f}<br>|difference|: %{y:.2f} mm<extra></extra>",
                )
            )
        fig.add_hline(
            y=float(threshold_m) * 1000.0,
            line_dash="dash",
            line_color=COLORS["threshold"],
            annotation_text=f"warning threshold ({threshold_m * 1000:.0f} mm)",
            annotation_position="top left",
            annotation_font_color=COLORS["threshold"],
        )
    return _style(fig, "Absolute sensor disagreement |D_U - D_TOF|", x_title, "Absolute difference (mm)")


def percent_disagreement_chart(df: pd.DataFrame, x_col: str, x_title: str) -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, "sensor_pct_diff", "Signed difference relative to TOF", COLORS["accent"], unit=" %", decimals=3)
    fig.add_hline(y=0.0, line_color="rgba(148,163,184,0.45)", line_width=1)
    return _style(fig, "Percentage disagreement relative to TOF (zero-denominator protected)", x_title, "Disagreement (% of TOF distance)")


def accel_chart(df: pd.DataFrame, x_col: str, x_title: str) -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, "accel_x_g", "Accel X", COLORS["x"], unit=" g", decimals=4)
    _line(fig, df, x_col, "accel_y_g", "Accel Y", COLORS["y"], unit=" g", decimals=4)
    _line(fig, df, x_col, "accel_z_g", "Accel Z", COLORS["z"], unit=" g", decimals=4)
    return _style(fig, "MPU6050 acceleration (bias-corrected)", x_title, "Acceleration (g)")


def gyro_chart(df: pd.DataFrame, x_col: str, x_title: str) -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, "gyro_x_dps", "Gyro X (roll rate)", COLORS["x"], unit=" deg/s", decimals=3)
    _line(fig, df, x_col, "gyro_y_dps", "Gyro Y (pitch rate)", COLORS["y"], unit=" deg/s", decimals=3)
    _line(fig, df, x_col, "gyro_z_dps", "Gyro Z (yaw rate)", COLORS["z"], unit=" deg/s", decimals=3)
    return _style(fig, "MPU6050 angular velocity (bias-corrected)", x_title, "Angular velocity (deg/s)")


def orientation_chart(df: pd.DataFrame, x_col: str, x_title: str, *, title: str = "Rover orientation - complementary-filtered pitch and roll") -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, "pitch_deg", "Pitch", COLORS["pitch"], unit=" deg", decimals=2)
    _line(fig, df, x_col, "roll_deg", "Roll", COLORS["roll"], unit=" deg", decimals=2)
    return _style(fig, title, x_title, "Angle (deg)")


def vertical_clearance_chart(df: pd.DataFrame, x_col: str, x_title: str, *, title: str = "Tilt-corrected vertical ground clearance") -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, "tilt_tof_m", "TOF400F vertical range", COLORS["tof"], unit=" m")
    _line(fig, df, x_col, "tilt_ultrasonic_m", "HC-SR04 vertical range", COLORS["ultrasonic"], unit=" m")
    return _style(fig, title, x_title, "Vertical distance to ground (m)")


def clearance_variation_chart(df: pd.DataFrame, x_col: str, x_title: str, *, reference_col: str = "tilt_tof_m", title: str = "Ground-clearance variation relative to median") -> go.Figure:
    fig = go.Figure()
    if df is not None and len(df) and reference_col in df.columns:
        base = pd.to_numeric(df[reference_col], errors="coerce")
        med = float(base.median()) if base.notna().any() else None
        if med is not None:
            for col, name, color in (
                ("tilt_tof_m", "TOF400F vertical range", COLORS["tof"]),
                ("tilt_ultrasonic_m", "HC-SR04 vertical range", COLORS["ultrasonic"]),
            ):
                if col in df.columns:
                    s = (pd.to_numeric(df[col], errors="coerce") - med) * 1000.0
                    x = pd.to_numeric(df[x_col], errors="coerce")
                    mask = x.notna() & s.notna()
                    if mask.any():
                        fig.add_trace(
                            go.Scatter(
                                x=x[mask],
                                y=s[mask],
                                mode="lines",
                                name=name,
                                line={"color": color, "width": 2},
                                connectgaps=False,
                                hovertemplate="x: %{x:.2f}<br>variation: %{y:.2f} mm<extra></extra>",
                            )
                        )
            fig.add_hline(y=0.0, line_color="rgba(148,163,184,0.4)", line_width=1)
    return _style(fig, title, x_title, "Variation from median (mm)")


def filtered_chart(
    df: pd.DataFrame,
    x_col: str,
    x_title: str,
    raw_col: str,
    filtered_col: str,
    *,
    y_title: str,
    title: str,
    raw_label: str = "Raw / processed",
    filtered_label: str = "Display filter",
) -> go.Figure:
    fig = go.Figure()
    _line(fig, df, x_col, raw_col, raw_label, COLORS["raw"], width=1.3, dash="dot")
    _line(fig, df, x_col, filtered_col, filtered_label, COLORS["filtered"], width=2.2)
    return _style(fig, title, x_title, y_title)


def quality_timeline_chart(proc_df: pd.DataFrame | None, missing_sequences: Iterable[int] | None = None) -> go.Figure:
    """Packet-level quality timeline: Valid / Warning / Invalid / Missing."""
    fig = go.Figure()
    categories = [(3, "Valid", COLORS["valid"], "circle"), (2, "Warning", COLORS["warning"], "diamond"), (1, "Invalid", COLORS["invalid"], "x"), (0, "Missing packet", COLORS["missing"], "cross")]
    if proc_df is not None and len(proc_df) and "sequence_no" in proc_df.columns:
        seq = pd.to_numeric(proc_df["sequence_no"], errors="coerce")
        y_vals: list[float] = []
        texts: list[str] = []
        for raw in proc_df["quality_flags"]:
            flags = parse_flags(raw)
            valid = True
            if "is_valid" in proc_df.columns:
                pass
            if flags and not all(f in config.WARNING_FLAGS for f in flags):
                y_vals.append(1.0)
            elif flags:
                y_vals.append(2.0)
            else:
                y_vals.append(3.0)
            texts.append(", ".join(config.FLAG_LABELS.get(f, f) for f in flags) or "No flags")
        if "is_valid" in proc_df.columns:
            # Rows flagged only by warnings but marked invalid still belong to Invalid.
            is_valid = pd.to_numeric(proc_df["is_valid"], errors="coerce").fillna(0).astype(bool).to_numpy()
            flags_lists = proc_df["quality_flags"].map(parse_flags)
            for i, (valid, fl) in enumerate(zip(is_valid, flags_lists)):
                if valid and fl:
                    y_vals[i] = 2.0
        df = pd.DataFrame({"sequence_no": seq, "y": y_vals, "text": texts}).dropna(subset=["sequence_no"])
        for level, name, color, symbol in categories[:3]:
            sub = df[df["y"] == level]
            if len(sub):
                fig.add_trace(
                    go.Scatter(
                        x=sub["sequence_no"],
                        y=sub["y"],
                        mode="markers",
                        name=name,
                        marker={"color": color, "size": 7, "symbol": symbol},
                        customdata=sub["text"],
                        hovertemplate="sequence %{x}<br>" + name + ": %{customdata}<extra></extra>",
                    )
                )
    missing = list(missing_sequences or [])
    if missing:
        fig.add_trace(
            go.Scatter(
                x=missing,
                y=[0.0] * len(missing),
                mode="markers",
                name="Missing packet",
                marker={"color": COLORS["missing"], "size": 8, "symbol": "cross"},
                hovertemplate="sequence %{x}<br>Missing packet (sequence gap)<extra></extra>",
            )
        )
    _style(fig, "Packet data quality timeline", "Packet sequence number", "Quality status")
    fig.update_yaxes(tickmode="array", tickvals=[0, 1, 2, 3], ticktext=["Missing", "Invalid", "Warning", "Valid"], range=[-0.6, 3.6], gridcolor="rgba(148,163,184,0.08)")
    return fig


def repeatability_chart(profiles: Mapping[str, tuple[np.ndarray, np.ndarray]], x_title: str, title: str = "Survey repeatability comparison - tilt-corrected ground clearance") -> go.Figure:
    fig = go.Figure()
    palette = [COLORS["tof"], COLORS["ultrasonic"], COLORS["pitch"], COLORS["roll"], COLORS["accent"], "#fb7185"]
    for i, (label, (x, y)) in enumerate(profiles.items()):
        xa = np.asarray(x, dtype=float)
        ya = np.asarray(y, dtype=float)
        mask = np.isfinite(xa) & np.isfinite(ya)
        if not mask.any():
            continue
        fig.add_trace(
            go.Scatter(
                x=xa[mask],
                y=ya[mask],
                mode="lines",
                name=f"{label} (SIMULATED)" if "SIM" in str(label).upper() else str(label),
                line={"color": palette[i % len(palette)], "width": 2},
                hovertemplate="x: %{x:.2f}<br>clearance: %{y:.4f} m<extra>" + str(label) + "</extra>",
            )
        )
    return _style(fig, title, x_title, "Vertical ground clearance (m)")


def x_axis_for_mode(df: pd.DataFrame | None, mode: str) -> tuple[str, str, str]:
    return x_axis_spec(df, mode)
