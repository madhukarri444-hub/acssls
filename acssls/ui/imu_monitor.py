"""Page 4 - IMU Monitoring (MPU6050)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

from .. import charts, config
from ..analytics import describe_series, vibration_metrics
from ..database import Database
from . import common


def _imu_stats(proc_df: pd.DataFrame) -> pd.DataFrame:
    cols = [
        ("Accel X (g, bias-corrected)", "accel_x_g", 1.0, 4),
        ("Accel Y (g, bias-corrected)", "accel_y_g", 1.0, 4),
        ("Accel Z (g, bias-corrected)", "accel_z_g", 1.0, 4),
        ("Accel magnitude (g)", "accel_magnitude_g", 1.0, 4),
        ("Gyro X / roll rate (deg/s, bias-corrected)", "gyro_x_dps", 1.0, 3),
        ("Gyro Y / pitch rate (deg/s, bias-corrected)", "gyro_y_dps", 1.0, 3),
        ("Gyro Z (deg/s, bias-corrected)", "gyro_z_dps", 1.0, 3),
        ("Pitch - complementary filter (deg)", "pitch_deg", 1.0, 3),
        ("Roll - complementary filter (deg)", "roll_deg", 1.0, 3),
        ("Pitch - accelerometer only (deg)", "pitch_acc_deg", 1.0, 3),
        ("Roll - accelerometer only (deg)", "roll_acc_deg", 1.0, 3),
    ]
    rows: list[dict[str, object]] = []
    for label, col, scale, digits in cols:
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
                "CV %": None if d["cv_pct"] is None else round(d["cv_pct"], 2),
            }
        )
    return pd.DataFrame(rows)


def render(db: Database) -> None:
    survey = common.get_active_survey(db)
    common.page_header(
        "IMU Monitoring",
        "MPU6050 acceleration, angular rate, fused rover orientation and vibration indicators. No position is derived from the IMU.",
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
        mode = common.x_axis_control(proc_df, "imu_x", default="station")
    x_col, x_title = common.x_axis_labels(proc_df, mode)
    calib = db.get_calibration(survey.get("calibration_id")) or db.get_active_calibration()
    with c2:
        st.caption(
            f"Calibration id {calib.id}: accel bias X/Y/Z = {calib.accel_bias_x_g * 1000:+.1f} / {calib.accel_bias_y_g * 1000:+.1f} / {calib.accel_bias_z_g * 1000:+.1f} mg; "
            f"gyro bias X/Y/Z = {calib.gyro_bias_x_dps:+.3f} / {calib.gyro_bias_y_dps:+.3f} / {calib.gyro_bias_z_dps:+.3f} deg/s; "
            f"mounting pitch/roll offsets = {calib.mounting_pitch_offset_deg:+.2f} / {calib.mounting_roll_offset_deg:+.2f} deg; complementary alpha = {calib.complementary_alpha:.3f}."
        )

    vm = vibration_metrics(proc_df)
    d_pitch = describe_series(proc_df["pitch_deg"])
    d_roll = describe_series(proc_df["roll_deg"])
    mpu_valid = int(pd.to_numeric(proc_df["pitch_deg"], errors="coerce").notna().sum())
    mpu_flagged = int(((pd.to_numeric(proc_df["is_valid"], errors="coerce").fillna(0).astype(bool)) & pd.to_numeric(proc_df["pitch_deg"], errors="coerce").isna()).sum())
    cards = [
        {"label": "Pitch (complementary)", "value": common.fmt(d_pitch["mean"], 3), "unit": "deg", "sub": f"Range {common.fmt(d_pitch['min'], 2)} to {common.fmt(d_pitch['max'], 2)} deg · std {common.fmt(d_pitch['std'], 3)} deg", "tone": "ok"},
        {"label": "Roll (complementary)", "value": common.fmt(d_roll["mean"], 3), "unit": "deg", "sub": f"Range {common.fmt(d_roll['min'], 2)} to {common.fmt(d_roll['max'], 2)} deg · std {common.fmt(d_roll['std'], 3)} deg", "tone": "ok"},
        {"label": "Accel magnitude", "value": common.fmt(vm.get("accel_mag_mean_g"), 4), "unit": "g", "sub": f"Std {common.fmt(vm.get('accel_mag_std_g'), 4, ' g')} - includes gravity and vibration", "tone": "info"},
        {"label": "Vibration RMS", "value": common.fmt(vm.get("vib_rms_g"), 4), "unit": "g", "sub": f"Peak {common.fmt(vm.get('vib_peak_g'), 4, ' g')} after gravity/tilt removal", "tone": "info"},
        {"label": "Gyro RMS", "value": common.fmt(vm.get("gyro_rms_dps"), 3), "unit": "deg/s", "sub": f"Peak {common.fmt(vm.get('gyro_peak_dps'), 3, ' deg/s')} across axes", "tone": "info"},
        {"label": "MPU6050 valid packets", "value": str(mpu_valid), "sub": f"of {len(proc_df)} · {mpu_flagged} invalid/flagged reading(s)", "tone": "ok" if mpu_valid == len(proc_df) else "warn"},
    ]
    common.render_kpis(cards, per_row=3)

    st.markdown("")
    common.show_plot(charts.orientation_chart(proc_df, x_col, x_title), key="imu_orient")
    cols = st.columns(2)
    with cols[0]:
        common.show_plot(charts.accel_chart(proc_df, x_col, x_title), key="imu_accel")
    with cols[1]:
        common.show_plot(charts.gyro_chart(proc_df, x_col, x_title), key="imu_gyro")

    # Filter transparency: accelerometer-only vs fused for pitch
    cmp_df = proc_df.copy()
    common.show_plot(
        charts.filtered_chart(
            cmp_df,
            x_col,
            x_title,
            raw_col="pitch_acc_deg",
            filtered_col="pitch_deg",
            y_title="Pitch angle (deg)",
            title="Pitch: accelerometer-only estimate vs complementary filter",
            raw_label="Accelerometer-only pitch",
            filtered_label="Complementary-filtered pitch",
        ),
        key="imu_pitch_cmp",
    )

    # Vibration residual
    mag = pd.to_numeric(proc_df["accel_magnitude_g"], errors="coerce")
    residual = mag - mag.rolling(11, center=True, min_periods=3).mean()
    vib_df = proc_df[[x_col]].copy()
    vib_df["vib_residual_g"] = residual * 1000.0
    common.show_plot(
        charts.single_series_chart(
            vib_df,
            x_col,
            x_title,
            "vib_residual_g",
            "Vibration residual",
            charts.COLORS["roll"],
            "Vibration indicator: dynamic acceleration residual (magnitude minus rolling mean, mg)",
            "Residual acceleration (mg)",
            unit=" mg",
            decimals=2,
        ),
        key="imu_vib",
    )

    common.section("IMU statistical summary", "Bias-corrected values as stored in processed_readings. Missing samples are excluded, never imputed.")
    common.df_table(_imu_stats(proc_df))

    with st.expander("Equations, axis convention and limitations"):
        st.markdown(
            "**Bias correction:** $a_{corr} = a_{raw} - b_a$, $\\omega_{corr} = \\omega_{raw} - b_\\omega$ (biases from the survey calibration record).\n\n"
            "**Accelerometer tilt:** $\\text{pitch} = \\arctan2(-a_x, \\sqrt{a_y^2 + a_z^2})$, $\\text{roll} = \\arctan2(a_y, a_z)$.\n\n"
            "**Complementary filter:** $\\theta_t = \\alpha\\,(\\theta_{t-1} + \\omega\\,\\Delta t) + (1-\\alpha)\\,\\theta_{acc}$, "
            "with pitch rate from gyro Y and roll rate from gyro X (documented convention), $\\alpha$ from the calibration record (default 0.98).\n\n"
            "**Vibration:** residual = accelerometer magnitude minus its centered 11-sample rolling mean; RMS and peak are computed over the survey.\n\n"
            "**Limitations:** dynamic (non-gravitational) accelerations corrupt the accelerometer tilt estimate; the MPU6050 is mounted on the chassis and is used only for orientation, tilt correction and vibration indication. "
            "It is **never integrated to estimate position or travelled distance**."
        )
    common.limitations_expander()
