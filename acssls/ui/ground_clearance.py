"""Page 5 - Ground-Clearance Analysis."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from .. import charts, config
from ..analytics import describe_series, has_station_data
from ..database import Database
from . import common


def render(db: Database) -> None:
    survey = common.get_active_survey(db)
    common.page_header(
        "Ground-Clearance Analysis",
        "Tilt-corrected vertical ground clearance from the downward-facing sensors, with relative ground profile and manual station coverage.",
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
        mode = common.x_axis_control(proc_df, "gc_x", default="station")
    x_col, x_title = common.x_axis_labels(proc_df, mode)
    calib = db.get_calibration(survey.get("calibration_id")) or db.get_active_calibration()
    with c2:
        st.caption(
            f"Tilt correction uses body pitch/roll (complementary filter) plus calibration mounting offsets "
            f"(TOF400F: {calib.tof_mounting}, HC-SR04: {calib.ultrasonic_mounting}). "
            "Vertical clearance is the perpendicular distance from each sensor to the ground plane below it."
        )

    tof_v = pd.to_numeric(proc_df["tilt_tof_m"], errors="coerce")
    u_v = pd.to_numeric(proc_df["tilt_ultrasonic_m"], errors="coerce")
    d_tof = describe_series(tof_v)
    d_u = describe_series(u_v)
    tilt_delta_mm = (pd.to_numeric(proc_df["tof_corrected_m"], errors="coerce") - tof_v) * 1000.0
    d_delta = describe_series(tilt_delta_mm)
    variation_mm = (tof_v - tof_v.median()) * 1000.0 if tof_v.notna().any() else pd.Series(dtype=float)
    d_var = describe_series(variation_mm)
    station_pct = 100.0 * float(pd.to_numeric(proc_df.get("station_m"), errors="coerce").notna().sum()) / len(proc_df)
    marks = db.list_station_marks(sid)
    ref_h = survey.get("reference_sensor_height_m")

    cards = [
        {"label": "Mean vertical clearance (TOF400F)", "value": common.fmt(d_tof["mean"], 4), "unit": "m", "sub": f"Median {common.fmt(d_tof['median'], 4, ' m')} · std {common.fmt(d_tof['std'], 4, ' m')}", "tone": "info"},
        {"label": "Mean vertical clearance (HC-SR04)", "value": common.fmt(d_u["mean"], 4), "unit": "m", "sub": f"Median {common.fmt(d_u['median'], 4, ' m')} · std {common.fmt(d_u['std'], 4, ' m')}", "tone": "info"},
        {"label": "Minimum clearance (TOF400F)", "value": common.fmt(d_tof["min"], 4), "unit": "m", "sub": f"Maximum {common.fmt(d_tof['max'], 4, ' m')} · range {common.fmt(d_tof['range'], 4, ' m')}", "tone": "warn" if (d_tof["min"] or 1) < 0.5 else "ok"},
        {"label": "Clearance variation (vs median)", "value": common.fmt(d_var["min"], 1) + " to " + common.fmt(d_var["max"], 1), "unit": "mm", "sub": f"P95 deviation magnitude {common.fmt(max(abs(d_var['min'] or 0), abs(d_var['max'] or 0)), 1, ' mm')}", "tone": "info"},
        {"label": "Tilt correction effect", "value": common.fmt(d_delta["mean"], 2), "unit": "mm", "sub": f"Max subtraction {common.fmt(abs(d_delta['min'] or 0), 2, ' mm')} (D - D*cos(pitch)*cos(roll))", "tone": "info"},
        {"label": "Station coverage", "value": f"{station_pct:.0f}", "unit": "%", "sub": f"{len(marks)} manual station mark(s); {int(pd.to_numeric(proc_df.get('station_m'), errors='coerce').notna().sum())} of {len(proc_df)} rows positioned", "tone": "ok" if station_pct > 90 else "warn"},
    ]
    common.render_kpis(cards, per_row=3)

    st.markdown("")
    common.show_plot(charts.vertical_clearance_chart(proc_df, x_col, x_title), key="gc_vertical")
    common.show_plot(
        charts.filtered_chart(
            proc_df,
            x_col,
            x_title,
            raw_col="tof_corrected_m",
            filtered_col="tilt_tof_m",
            y_title="Distance to ground (m)",
            title="TOF400F: calibrated distance vs tilt-corrected vertical clearance",
            raw_label="Calibrated distance (no tilt correction)",
            filtered_label="Tilt-corrected vertical clearance",
        ),
        key="gc_tilt_compare",
    )
    common.show_plot(charts.clearance_variation_chart(proc_df, x_col, x_title), key="gc_variation")

    # ------------------------------------------------------------ relative profile
    common.section("Relative ground-clearance profile")
    if ref_h is not None:
        ref_h = float(ref_h)
        prof_df = proc_df[[x_col]].copy()
        prof_df["relative_ground_z_m"] = ref_h - tof_v
        d_z = describe_series(prof_df["relative_ground_z_m"])
        st.caption(
            f"Reference sensor height Zs = {ref_h:.3f} m (operator-entered, assumed constant). Using Zg = Zs - Dv with the TOF400F vertical range, "
            "the plot below is a **relative ground-height estimate**, not a surveyed absolute elevation."
        )
        common.show_plot(
            charts.single_series_chart(
                prof_df,
                x_col,
                x_title,
                "relative_ground_z_m",
                "Relative ground height Zg",
                charts.COLORS["pitch"],
                "Relative ground-height estimate: Zg = Zs - Dv (Zs assumed constant, not surveyed)",
                "Ground height relative to assumed sensor reference (m)",
                decimals=4,
            ),
            key="gc_profile",
        )
        st.caption(f"Zg statistics: n = {d_z['count']}, mean {common.fmt(d_z['mean'], 4, ' m')}, min {common.fmt(d_z['min'], 4, ' m')}, max {common.fmt(d_z['max'], 4, ' m')}, std {common.fmt(d_z['std'], 4, ' m')}.")
    else:
        common.banner(
            "Reference sensor height Zs is not recorded for this survey, so the ground elevation formula "
            "<b>Zg = Zs - Dv</b> is not applied. The charts above show <b>relative ground clearance</b> only.",
            "info",
        )

    # ------------------------------------------------------------ station marks
    with st.expander(f"Manual station marks ({len(marks)})", expanded=False):
        if marks:
            mark_df = pd.DataFrame(
                [
                    {
                        "Mark ID": m.get("id"),
                        "Sequence": m.get("sequence_no"),
                        "Station (m)": m.get("station_m"),
                        "Source": "SIMULATED" if m.get("is_simulated") else (m.get("source") or "operator"),
                        "Note": m.get("note") or "",
                        "Recorded (UTC)": m.get("recorded_at"),
                    }
                    for m in marks
                ]
            )
            common.df_table(mark_df)
            st.caption(
                "Stations are assigned only between the first and last mark (manual linear interpolation by sequence number); "
                "rows outside that range keep station = blank and are never extrapolated. "
                "No encoder or GPS exists, so station values rely entirely on independently measured operator marks."
            )
        else:
            st.caption("No manual station marks recorded. Add them in **Survey Management** to enable station-based plots.")

    with st.expander("Equations, assumptions and limitations"):
        st.markdown(
            "**Tilt correction:** $D_v = D_{corr} \\cdot \\cos(\\theta_{pitch} + \\theta_{mount,pitch}) \\cdot \\cos(\\theta_{roll} + \\theta_{mount,roll})$, "
            "applied separately to the TOF400F and HC-SR04 calibrated distances.\n\n"
            "**Ground elevation:** $Z_g = Z_s - D_v$ is only computed when a reference sensor height $Z_s$ is recorded; "
            "because $Z_s$ is entered manually and assumed constant, the result is a **relative** ground-height estimate. Absolute elevation would require independent surveying of $Z_s$ along the span.\n\n"
            "**Why relative clearance matters:** without an encoder, GPS or surveyed stations, the rover cannot claim absolute position, absolute elevation, cable sag or cable geometry. "
            "Time and manual-station axes show how ground clearance varies along the traversed path; sag calculation requires additional hardware beyond Phase 1.\n\n"
            "**Clearance variation** is expressed in millimetres relative to the median vertical clearance of the survey."
        )
    common.limitations_expander()
