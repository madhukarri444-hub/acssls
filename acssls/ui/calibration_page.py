"""Page 6 - Calibration."""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from .. import config
from ..calculations import (
    Calibration,
    estimate_mpu_bias,
    single_point_offset,
    speed_of_sound_mps,
    two_point_calibration,
)
from ..database import Database
from . import common

_KEYS = {
    "name": "cal_name",
    "tof_scale": "cal_tof_scale",
    "tof_offset_mm": "cal_tof_offset_mm",
    "ultrasonic_offset_mm": "cal_ultrasonic_offset_mm",
    "accel_bias_x_g": "cal_accel_bias_x_g",
    "accel_bias_y_g": "cal_accel_bias_y_g",
    "accel_bias_z_g": "cal_accel_bias_z_g",
    "gyro_bias_x_dps": "cal_gyro_bias_x_dps",
    "gyro_bias_y_dps": "cal_gyro_bias_y_dps",
    "gyro_bias_z_dps": "cal_gyro_bias_z_dps",
    "mounting_pitch_offset_deg": "cal_mount_pitch",
    "mounting_roll_offset_deg": "cal_mount_roll",
    "sensor_separation_m": "cal_sensor_sep",
    "reference_temperature_c": "cal_ref_temp",
    "complementary_alpha": "cal_alpha",
    "tof_mounting": "cal_tof_mounting",
    "ultrasonic_mounting": "cal_us_mounting",
    "notes": "cal_notes",
    "activate": "cal_activate",
}

_DEFAULTS: dict[str, Any] = {
    "name": "Bench calibration",
    "tof_scale": 1.0,
    "tof_offset_mm": 0.0,
    "ultrasonic_offset_mm": 0.0,
    "accel_bias_x_g": 0.0,
    "accel_bias_y_g": 0.0,
    "accel_bias_z_g": 0.0,
    "gyro_bias_x_dps": 0.0,
    "gyro_bias_y_dps": 0.0,
    "gyro_bias_z_dps": 0.0,
    "mounting_pitch_offset_deg": 0.0,
    "mounting_roll_offset_deg": 0.0,
    "sensor_separation_m": 0.0,
    "reference_temperature_c": config.DEFAULT_TEMPERATURE_C,
    "complementary_alpha": config.DEFAULT_COMPLEMENTARY_ALPHA,
    "tof_mounting": "Downward",
    "ultrasonic_mounting": "Downward",
    "notes": "",
    "activate": True,
}


def _init_state() -> None:
    for field, key in _KEYS.items():
        st.session_state.setdefault(key, _DEFAULTS[field])


def _apply(field: str, value: Any) -> None:
    st.session_state[_KEYS[field]] = value


def _signed_mm(value: float | None, digits: int = 2) -> str:
    return common.fmt(value, digits, " mm", scale=1000.0)


def render(db: Database) -> None:
    _init_state()
    common.page_header(
        "Calibration",
        "Calibration records, reference-distance calculators, MPU6050 bias estimation and reprocessing of preserved raw telemetry.",
    )
    common.show_flash()

    # ------------------------------------------------------- active calibration
    active = db.get_active_calibration()
    common.section("Active calibration (used for new surveys and live processing)")
    active_survey_cal = None
    survey = common.get_active_survey(db)
    if survey is not None:
        active_survey_cal = db.get_calibration(survey.get("calibration_id"))
    cards = [
        {"label": "Active record", "value": f"#{active.id}", "sub": active.name, "tone": "info"},
        {"label": "TOF400F scale / offset", "value": f"{active.tof_scale:.5f}", "sub": f"Offset b = {active.tof_offset_m:+.5f} m ({active.tof_offset_m * 1000:+.2f} mm)", "tone": "info"},
        {"label": "HC-SR04 offset", "value": f"{active.ultrasonic_offset_m * 1000:+.2f}", "unit": "mm", "sub": f"Sound speed {speed_of_sound_mps(active.reference_temperature_c):.2f} m/s at assumed {active.reference_temperature_c:.1f} degC", "tone": "info"},
        {"label": "Complementary filter alpha", "value": f"{active.complementary_alpha:.3f}", "sub": f"Mounting offsets pitch {active.mounting_pitch_offset_deg:+.2f} deg / roll {active.mounting_roll_offset_deg:+.2f} deg", "tone": "info"},
    ]
    common.render_kpis(cards, per_row=4)
    st.caption(
        f"MPU6050 corrections (subtracted): accel bias X/Y/Z = {active.accel_bias_x_g:+.4f} / {active.accel_bias_y_g:+.4f} / {active.accel_bias_z_g:+.4f} g; "
        f"gyro bias X/Y/Z = {active.gyro_bias_x_dps:+.3f} / {active.gyro_bias_y_dps:+.3f} / {active.gyro_bias_z_dps:+.3f} deg/s; sensor separation {active.sensor_separation_m:.3f} m. "
        "Calibration is applied to processed readings only; raw telemetry is never modified."
    )

    # ------------------------------------------------------------- calculators
    with st.expander("Reference-distance calculators and MPU6050 bias estimator", expanded=False):
        st.markdown("#### TOF400F two-point calibration")
        st.caption("Measure two reference distances with a tape. Enter the raw TOF reading D (mm -> m) for each point. Solves reference = a * measured + b.")
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            ref1 = st.number_input("Reference distance 1 (m)", min_value=0.01, max_value=10.0, value=0.500, step=0.010, format="%.3f", key="calc_tof_ref1")
        with c2:
            meas1_mm = st.number_input("Raw TOF reading 1 (mm)", min_value=1.0, max_value=5000.0, value=500.0, step=1.0, format="%.1f", key="calc_tof_meas1")
        with c3:
            ref2 = st.number_input("Reference distance 2 (m)", min_value=0.01, max_value=10.0, value=1.500, step=0.010, format="%.3f", key="calc_tof_ref2")
        with c4:
            meas2_mm = st.number_input("Raw TOF reading 2 (mm)", min_value=1.0, max_value=5000.0, value=1500.0, step=1.0, format="%.1f", key="calc_tof_meas2")
        try:
            scale, offset_m = two_point_calibration(ref1, meas1_mm / 1000.0, ref2, meas2_mm / 1000.0)
            tot_cols = st.columns([1.0, 1.0, 1.0])
            with tot_cols[0]:
                st.metric("TOF scale a", f"{scale:.6f}")
            with tot_cols[1]:
                st.metric("TOF offset b (m)", f"{offset_m:+.6f}")
            with tot_cols[2]:
                st.write("")
                if st.button("Apply TOF values to form", key="calc_apply_tof"):
                    _apply("tof_scale", float(scale))
                    _apply("tof_offset_mm", float(offset_m * 1000.0))
                    st.success("TOF scale and offset copied into the calibration form below.")
        except ValueError as exc:
            st.warning(f"TOF calibration not solvable: {exc}")

        st.divider()
        st.markdown("#### HC-SR04 single-point offset")
        st.caption("Offset correction b = reference - measured (metres), added to the echo-time distance. Use a flat hard target at normal incidence.")
        u1, u2, u3 = st.columns(3)
        with u1:
            ref_u = st.number_input("Reference distance (m)", min_value=0.05, max_value=4.0, value=0.800, step=0.010, format="%.3f", key="calc_us_ref")
        with u2:
            meas_u = st.number_input("Measured HC-SR04 distance (m)", min_value=0.01, max_value=4.0, value=0.806, step=0.001, format="%.4f", key="calc_us_meas")
        with u3:
            st.write("")
            if st.button("Apply ultrasonic offset to form", key="calc_apply_us"):
                _apply("ultrasonic_offset_mm", float(single_point_offset(ref_u, meas_u) * 1000.0))
                st.success("Ultrasonic offset copied into the calibration form below.")
        st.caption(f"Current inputs give offset b = {single_point_offset(ref_u, meas_u) * 1000:+.2f} mm.")

        st.divider()
        st.markdown("#### MPU6050 bias estimator")
        st.caption(
            "Assumes the rover is stationary and level with the MPU6050 Z axis pointing up. Accelerometer X/Y biases and all gyro biases are sample means; "
            "Z bias is mean(az) - 1 g. Use raw readings from a dedicated stationary survey (no motion)."
        )
        surveys = db.list_surveys()
        if surveys:
            labels = {
                s["survey_id"]: f"{s['survey_id']} · {s['status']} · {'SIMULATED' if s.get('is_simulated') else 'field'} · {s.get('reading_count', 0)} readings"
                for s in surveys
            }
            mp_cols = st.columns([2.2, 1.0, 1.0])
            with mp_cols[0]:
                mpu_survey = st.selectbox("Survey with stationary samples", options=[s["survey_id"] for s in surveys], format_func=lambda v: labels[v], key="calc_mpu_survey")
            with mp_cols[1]:
                level_z = st.number_input("Level Z magnitude (g)", min_value=0.80, max_value=1.20, value=1.0, step=0.001, format="%.3f", key="calc_mpu_level_z")
            with mp_cols[2]:
                st.write("")
                estimate_clicked = st.button("Estimate biases", key="calc_mpu_estimate")
            if estimate_clicked or st.session_state.get("_calc_mpu_survey_result", {}).get("survey_id") == mpu_survey:
                raw_df = db.fetch_raw_df(mpu_survey)
                try:
                    est = estimate_mpu_bias(raw_df, level_z_g=float(level_z))
                except ValueError as exc:
                    st.warning(str(exc))
                else:
                    st.session_state["_calc_mpu_survey_result"] = {"survey_id": mpu_survey, "estimate": est}
                    est_df = pd.DataFrame(
                        [
                            {"Correction (subtracted)": "Accel bias X (g)", "Value": round(est["accel_bias_x_g"], 5)},
                            {"Correction (subtracted)": "Accel bias Y (g)", "Value": round(est["accel_bias_y_g"], 5)},
                            {"Correction (subtracted)": "Accel bias Z (g)", "Value": round(est["accel_bias_z_g"], 5)},
                            {"Correction (subtracted)": "Gyro bias X (deg/s)", "Value": round(est["gyro_bias_x_dps"], 4)},
                            {"Correction (subtracted)": "Gyro bias Y (deg/s)", "Value": round(est["gyro_bias_y_dps"], 4)},
                            {"Correction (subtracted)": "Gyro bias Z (deg/s)", "Value": round(est["gyro_bias_z_dps"], 4)},
                        ]
                    )
                    common.df_table(est_df)
                    if st.session_state.get("_calc_mpu_survey_result", {}).get("survey_id") == mpu_survey:
                        if st.button("Apply MPU biases to form", key="calc_apply_mpu"):
                            result = st.session_state["_calc_mpu_survey_result"]["estimate"]
                            for field in (
                                "accel_bias_x_g",
                                "accel_bias_y_g",
                                "accel_bias_z_g",
                                "gyro_bias_x_dps",
                                "gyro_bias_y_dps",
                                "gyro_bias_z_dps",
                            ):
                                _apply(field, float(result[field]))
                            st.success("MPU6050 biases copied into the calibration form below.")
        else:
            st.caption("No surveys available yet. Create a survey and record stationary samples first.")

    # ------------------------------------------------------------ create form
    common.section("Create calibration record", "Stored in calibration_records with a timestamp. Raw telemetry is preserved; processed data reference the calibration id.")
    with st.form("calibration_form", clear_on_submit=False):
        f1, f2, f3 = st.columns(3)
        with f1:
            st.markdown("**Identity and TOF400F**")
            name = st.text_input("Calibration name", key=_KEYS["name"])
            tof_scale = st.number_input("TOF scale a (dimensionless)", min_value=0.1, max_value=10.0, step=0.0001, format="%.5f", key=_KEYS["tof_scale"])
            tof_offset_mm = st.number_input("TOF offset b (mm) - added", min_value=-500.0, max_value=500.0, step=0.5, format="%.2f", key=_KEYS["tof_offset_mm"])
            tof_mounting = st.selectbox("TOF400F mounting", ["Downward", "Forward", "Backward"], key=_KEYS["tof_mounting"])
        with f2:
            st.markdown("**HC-SR04 and environment**")
            us_offset_mm = st.number_input("HC-SR04 offset (mm) - added", min_value=-500.0, max_value=500.0, step=0.5, format="%.2f", key=_KEYS["ultrasonic_offset_mm"])
            us_mounting = st.selectbox("HC-SR04 mounting", ["Downward", "Forward", "Backward"], key=_KEYS["ultrasonic_mounting"])
            ref_temp = st.number_input("Reference air temperature (degC)", min_value=-40.0, max_value=80.0, step=0.5, format="%.1f", key=_KEYS["reference_temperature_c"])
            sensor_sep = st.number_input("Sensor separation (m)", min_value=0.0, max_value=5.0, step=0.005, format="%.3f", key=_KEYS["sensor_separation_m"])
        with f3:
            st.markdown("**MPU6050 and mounting**")
            alpha = st.number_input("Complementary filter alpha", min_value=0.0, max_value=1.0, step=0.001, format="%.3f", key=_KEYS["complementary_alpha"])
            mount_p = st.number_input("Mounting pitch offset (deg)", min_value=-180.0, max_value=180.0, step=0.1, format="%.2f", key=_KEYS["mounting_pitch_offset_deg"])
            mount_r = st.number_input("Mounting roll offset (deg)", min_value=-180.0, max_value=180.0, step=0.1, format="%.2f", key=_KEYS["mounting_roll_offset_deg"])

        st.markdown("**MPU6050 biases (subtracted from raw readings)**")
        b1, b2, b3, b4, b5, b6 = st.columns(6)
        with b1:
            ax = st.number_input("Accel bias X (g)", min_value=-2.0, max_value=2.0, step=0.001, format="%.4f", key=_KEYS["accel_bias_x_g"])
        with b2:
            ay = st.number_input("Accel bias Y (g)", min_value=-2.0, max_value=2.0, step=0.001, format="%.4f", key=_KEYS["accel_bias_y_g"])
        with b3:
            az = st.number_input("Accel bias Z (g)", min_value=-2.0, max_value=2.0, step=0.001, format="%.4f", key=_KEYS["accel_bias_z_g"])
        with b4:
            gx = st.number_input("Gyro bias X (deg/s)", min_value=-100.0, max_value=100.0, step=0.01, format="%.3f", key=_KEYS["gyro_bias_x_dps"])
        with b5:
            gy = st.number_input("Gyro bias Y (deg/s)", min_value=-100.0, max_value=100.0, step=0.01, format="%.3f", key=_KEYS["gyro_bias_y_dps"])
        with b6:
            gz = st.number_input("Gyro bias Z (deg/s)", min_value=-100.0, max_value=100.0, step=0.01, format="%.3f", key=_KEYS["gyro_bias_z_dps"])

        notes = st.text_area("Notes / procedure reference", key=_KEYS["notes"], height=70)
        activate = st.checkbox("Set as active calibration after saving", key=_KEYS["activate"])
        submitted = st.form_submit_button("Save calibration record", type="primary")
        if submitted:
            payload = {
                "name": name,
                "tof_scale": float(tof_scale),
                "tof_offset_m": float(tof_offset_mm) / 1000.0,
                "ultrasonic_offset_m": float(us_offset_mm) / 1000.0,
                "accel_bias_x_g": float(ax),
                "accel_bias_y_g": float(ay),
                "accel_bias_z_g": float(az),
                "gyro_bias_x_dps": float(gx),
                "gyro_bias_y_dps": float(gy),
                "gyro_bias_z_dps": float(gz),
                "mounting_pitch_offset_deg": float(mount_p),
                "mounting_roll_offset_deg": float(mount_r),
                "sensor_separation_m": float(sensor_sep),
                "reference_temperature_c": float(ref_temp),
                "complementary_alpha": float(alpha),
                "tof_mounting": tof_mounting,
                "ultrasonic_mounting": us_mounting,
                "notes": notes,
            }
            try:
                new_id = db.create_calibration(payload, activate=bool(activate), source="app")
            except ValueError as exc:
                st.error(f"Calibration not saved: {exc}")
            else:
                common.set_flash("success", f"Calibration record #{new_id} '{name.strip()}' saved" + (" and activated." if activate else "."))
                st.rerun()

    # -------------------------------------------------------------- history
    common.section("Calibration history", "Each processed reading stores the calibration id used. Reprocessing re-derives processed readings from preserved raw packets.")
    cals = db.list_calibrations()
    if cals:
        hist_rows = []
        for c in cals:
            hist_rows.append(
                {
                    "ID": c["id"],
                    "Name": c["name"],
                    "Active": "YES" if c["is_active"] else "",
                    "Created (UTC)": c["created_at"],
                    "TOF scale": round(float(c["tof_scale"]), 5),
                    "TOF offset (mm)": round(float(c["tof_offset_m"]) * 1000.0, 2),
                    "US offset (mm)": round(float(c["ultrasonic_offset_m"]) * 1000.0, 2),
                    "Alpha": round(float(c["complementary_alpha"]), 3),
                    "Ref temp (C)": float(c["reference_temperature_c"]),
                    "Notes": (c.get("notes") or "")[:60],
                }
            )
        common.df_table(pd.DataFrame(hist_rows))

        a1, a2 = st.columns([1.4, 1.0])
        cal_labels = {c["id"]: f"#{c['id']} · {c['name']}" + (" (active)" if c["is_active"] else "") for c in cals}
        with a1:
            sel_id = st.selectbox("Calibration record", options=list(cal_labels.keys()), format_func=lambda v: cal_labels[v], key="cal_activate_select")
        with a2:
            st.write("")
            if st.button("Activate selected calibration", key="cal_activate_btn", width="stretch"):
                try:
                    db.activate_calibration(int(sel_id), source="app")
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    common.set_flash("success", f"Calibration #{sel_id} activated for new surveys and live processing.")
                    st.rerun()

        st.markdown("#### Reprocess a survey with a calibration")
        st.caption(
            "Deletes only derived processed_readings for the survey and replays the preserved raw packets in timestamp order with the chosen calibration "
            "(fusion state restarts, outlier flags and manual stations are recomputed). The survey's calibration_id is updated. Raw telemetry is untouched."
        )
        r1, r2, r3 = st.columns([1.4, 1.6, 1.0])
        with r1:
            target_sid = st.selectbox(
                "Survey to reprocess",
                options=[s["survey_id"] for s in surveys],
                format_func=lambda v: f"{v} · {next(s['status'] for s in surveys if s['survey_id'] == v)}" if surveys else v,
                key="cal_reprocess_survey",
            ) if surveys else None
        with r2:
            reprocess_cal = st.selectbox("Calibration to apply", options=list(cal_labels.keys()), index=list(cal_labels.keys()).index(int(sel_id)) if int(sel_id) in cal_labels else 0, format_func=lambda v: cal_labels[v], key="cal_reprocess_cal")
        with r3:
            st.write("")
            reprocess_clicked = st.button("Reprocess survey", key="cal_reprocess_btn", width="stretch")
        if reprocess_clicked and target_sid is not None:
            try:
                count = db.reprocess_survey(target_sid, calibration_id=int(reprocess_cal), source="app")
            except ValueError as exc:
                st.error(f"Reprocessing failed: {exc}")
            else:
                common.set_flash("success", f"Survey '{target_sid}' reprocessed from raw telemetry: {count} processed readings with calibration #{reprocess_cal}.")
                st.rerun()
    else:
        st.caption("No calibration records found.")

    with st.expander("Calibration procedures", expanded=False):
        st.markdown(
            "**TOF400F (two-point, in metres).** Place a flat target at two accurately measured distances (e.g. 0.5 m and 1.5 m) below the sensor. "
            "Record the raw sensor output in mm, convert to metres, and solve `reference = a * measured + b` using the calculator above.\n\n"
            "**HC-SR04 (single-point offset).** With a hard flat target at a tape-measured distance, compute `b = reference - measured` and apply it as the ultrasonic offset. "
            "Set the reference air temperature for the sound-speed equation; if the site temperature is unknown, record the assumed value and state it in the report.\n\n"
            "**MPU6050 (six-position or stationary bias).** Keep the rover stationary and level; average at least 100 raw samples to estimate accelerometer and gyro biases. "
            "For best accuracy repeat with the sensor in different orientations and average the gyro means. Mounting offsets account for any tilt of the sensor board relative to the chassis; "
            "the complementary filter alpha is typically 0.95-0.99 (higher = more gyro trust).\n\n"
            "**Versioning.** Never edit raw telemetry. Create a new calibration record, activate it, and reprocess the survey; processed readings are tagged with the calibration id used."
        )
    common.limitations_expander()
