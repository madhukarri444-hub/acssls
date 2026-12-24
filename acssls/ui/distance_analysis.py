"""Page 3 - Distance Sensor Analysis (TOF400F vs HC-SR04)."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from .. import charts, config
from ..analytics import describe_series
from ..database import Database
from ..processing import parse_flags
from . import common

_DIST_FLAGS = {
    config.FLAG_TOF_MISSING,
    config.FLAG_TOF_INVALID_STATUS,
    config.FLAG_TOF_OUT_OF_RANGE,
    config.FLAG_U_MISSING,
    config.FLAG_U_INVALID_STATUS,
    config.FLAG_U_OUT_OF_RANGE,
    config.FLAG_DISAGREEMENT,
}


def _stats_table(proc_df: pd.DataFrame) -> pd.DataFrame:
    series = [
        ("TOF400F calibrated distance (m)", "tof_corrected_m", 1.0, 4),
        ("HC-SR04 calibrated distance (m)", "ultrasonic_corrected_m", 1.0, 4),
        ("TOF400F vertical range (m)", "tilt_tof_m", 1.0, 4),
        ("HC-SR04 vertical range (m)", "tilt_ultrasonic_m", 1.0, 4),
        ("Signed difference E = U - TOF (mm)", "sensor_diff_m", 1000.0, 2),
        ("Absolute difference |E| (mm)", "sensor_abs_diff_m", 1000.0, 2),
        ("Relative difference (% of TOF)", "sensor_pct_diff", 1.0, 3),
    ]
    rows: list[dict[str, object]] = []
    for label, col, scale, digits in series:
        if col not in proc_df.columns:
            continue
        d = describe_series(pd.to_numeric(proc_df[col], errors="coerce") * scale)
        rows.append(
            {
                "Series": label,
                "n": d["count"],
                "Mean": None if d["mean"] is None else round(d["mean"], digits),
                "Std": None if d["std"] is None else round(d["std"], digits),
                "Min": None if d["min"] is None else round(d["min"], digits),
                "Max": None if d["max"] is None else round(d["max"], digits),
                "Median": None if d["median"] is None else round(d["median"], digits),
                "P95": None if d["p95"] is None else round(d["p95"], digits),
                "CV %": None if d["cv_pct"] is None else round(d["cv_pct"], 2),
            }
        )
    return pd.DataFrame(rows)


def _distance_flags_table(proc_df: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for _, r in proc_df.iterrows():
        flags = [f for f in parse_flags(r.get("quality_flags")) if f in _DIST_FLAGS]
        if not flags:
            continue
        rows.append(
            {
                "Sequence": int(r["sequence_no"]),
                "Time (s)": round(float(r["time_s"]), 2) if pd.notna(r.get("time_s")) else None,
                "TOF (m)": None if pd.isna(r.get("tof_corrected_m")) else round(float(r["tof_corrected_m"]), 4),
                "US (m)": None if pd.isna(r.get("ultrasonic_corrected_m")) else round(float(r["ultrasonic_corrected_m"]), 4),
                "|E| (mm)": None if pd.isna(r.get("sensor_abs_diff_m")) else round(float(r["sensor_abs_diff_m"]) * 1000.0, 2),
                "Flags": ", ".join(config.FLAG_LABELS.get(f, f) for f in flags),
            }
        )
    return pd.DataFrame(rows)


def render(db: Database) -> None:
    survey = common.get_active_survey(db)
    common.page_header(
        "Distance Sensor Analysis",
        "Calibrated TOF400F and HC-SR04 ground-distance comparison, sensor agreement and quality flags.",
        common.survey_badges(survey),
    )
    common.show_flash()
    if survey is None:
        st.info("No survey selected. Create one in **Survey Management**.")
        return
    sid = survey["survey_id"]
    common.simulated_notice(survey)
    proc_df = db.fetch_processed_df(sid)
    if len(proc_df) == 0:
        st.info("No processed readings for this survey yet. Record telemetry or launch the simulated feed on **Live Sensor Monitoring**.")
        return

    c1, c2 = st.columns([1.0, 2.4])
    with c1:
        mode = common.x_axis_control(proc_df, "dist_x", default="station")
    x_col, x_title = common.x_axis_labels(proc_df, mode)
    calib = db.get_calibration(survey.get("calibration_id")) or db.get_active_calibration()
    with c2:
        st.caption(
            f"Calibration: **{calib.name}** (id {calib.id}) - TOF scale {calib.tof_scale:.5f}, TOF offset {calib.tof_offset_m * 1000:.1f} mm, "
            f"HC-SR04 offset {calib.ultrasonic_offset_m * 1000:.1f} mm, sound speed {331.3 + 0.606 * calib.reference_temperature_c:.2f} m/s at assumed {calib.reference_temperature_c:.1f} degC."
        )

    d_abs = describe_series(pd.to_numeric(proc_df["sensor_abs_diff_m"], errors="coerce") * 1000.0)
    d_signed = describe_series(pd.to_numeric(proc_df["sensor_diff_m"], errors="coerce") * 1000.0)
    d_pct = describe_series(pd.to_numeric(proc_df["sensor_pct_diff"], errors="coerce"))
    d_tof = describe_series(proc_df["tof_corrected_m"])
    warn_count = sum(1 for _, r in proc_df.iterrows() if config.FLAG_DISAGREEMENT in parse_flags(r.get("quality_flags")))
    cards = [
        {"label": "TOF400F valid readings", "value": str(int(pd.to_numeric(proc_df["tof_corrected_m"], errors="coerce").notna().sum())), "sub": f"of {len(proc_df)} packets", "tone": "ok"},
        {"label": "HC-SR04 valid readings", "value": str(int(pd.to_numeric(proc_df["ultrasonic_corrected_m"], errors="coerce").notna().sum())), "sub": f"of {len(proc_df)} packets", "tone": "ok"},
        {"label": "Mean signed difference", "value": common.fmt(d_signed["mean"], 2), "unit": "mm", "sub": "E = HC-SR04 - TOF400F (calibrated)", "tone": "info"},
        {"label": "Mean |difference|", "value": common.fmt(d_abs["mean"], 2), "unit": "mm", "sub": f"Median {common.fmt(d_abs['median'], 2, ' mm')} · max {common.fmt(d_abs['max'], 2, ' mm')}", "tone": "ok" if (d_abs["mean"] or 0) <= config.DISAGREEMENT_WARN_M * 1000 else "warn"},
        {"label": "Mean relative difference", "value": common.fmt(d_pct["mean"], 3), "unit": "%", "sub": "Relative to TOF distance (zero-denominator protected)", "tone": "info"},
        {"label": "Disagreement warnings", "value": str(warn_count), "sub": f"|E| above {config.DISAGREEMENT_WARN_M * 1000:.0f} mm threshold", "tone": "warn" if warn_count else "ok"},
    ]
    common.render_kpis(cards, per_row=3)

    st.markdown("")
    common.show_plot(charts.distance_chart(proc_df, x_col, x_title), key="dist_both")
    cols = st.columns(2)
    with cols[0]:
        common.show_plot(
            charts.single_series_chart(proc_df, x_col, x_title, "tof_corrected_m", "TOF400F calibrated", charts.COLORS["tof"], "TOF400F calibrated ground distance", "Corrected distance (m)"),
            key="dist_tof",
        )
    with cols[1]:
        common.show_plot(
            charts.single_series_chart(proc_df, x_col, x_title, "ultrasonic_corrected_m", "HC-SR04 calibrated", charts.COLORS["ultrasonic"], "HC-SR04 calibrated ground distance", "Corrected distance (m)"),
            key="dist_us",
        )
    common.show_plot(charts.disagreement_chart(proc_df, x_col, x_title), key="dist_abs")
    common.show_plot(charts.percent_disagreement_chart(proc_df, x_col, x_title), key="dist_pct")

    common.section("Statistical summary", "NaN / missing values are excluded pairwise; no values are imputed.")
    common.df_table(_stats_table(proc_df))

    common.section("Flagged distance packets", "Packets carrying TOF, ultrasonic or sensor-disagreement flags. Values are shown as stored; nothing is replaced.")
    flags_df = _distance_flags_table(proc_df)
    if len(flags_df):
        common.df_table(flags_df)
    else:
        st.caption("No distance-related flags in this survey.")

    with st.expander("Equations and interpretation"):
        st.markdown(
            "**TOF400F (calibrated):** $D_{TOF,c} = (D_{measured,mm}/1000)\\,a_T + b_T$ (metres).\n\n"
            "**HC-SR04:** $D_{raw} = t_{echo}\\,v_s/2$ with $v_s = 331.3 + 0.606\\,T$ m/s; $D_{U,c} = D_{raw} + b_U$. "
            "The temperature $T$ is a configured reference assumption (no temperature sensor).\n\n"
            "**Comparison:** $E = D_{U,c} - D_{TOF,c}$; absolute difference $|E|$; relative difference $= 100\\,E / D_{TOF,c}$ "
            "(undefined and reported as '-' when $|D_{TOF,c}| < 10^{-6}$ m).\n\n"
            "**Expected behaviour:** the two sensors have different beam widths (TOF400F narrow laser spot vs HC-SR04 wide ultrasonic cone), "
            "so short grass, obstacles or slope changes can legitimately cause disagreement. A warning flag means 'inspect', not 'bad data'."
        )
    common.limitations_expander()
