"""Page 2 - Live Sensor Monitoring."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from .. import charts, config
from ..database import Database
from ..processing import parse_flags
from ..runtime import get_runtime
from . import common


def _latest_cards(raw_df: pd.DataFrame, proc_df: pd.DataFrame) -> list[dict]:
    raw = raw_df.iloc[-1]
    proc = proc_df.iloc[-1]
    tof_ok = pd.notna(proc.get("tof_corrected_m"))
    u_ok = pd.notna(proc.get("ultrasonic_corrected_m"))
    mpu_ok = pd.notna(proc.get("pitch_deg"))
    return [
        {"label": "TOF400F raw", "value": common.fmt(raw.get("tof_distance_mm"), 1), "unit": "mm", "sub": f"Corrected {common.fmt(proc.get('tof_corrected_m'), 3, ' m')}" if tof_ok else "Invalid / missing", "tone": "ok" if tof_ok else "warn"},
        {"label": "HC-SR04 raw", "value": common.fmt(raw.get("ultrasonic_distance_cm"), 1), "unit": "cm", "sub": f"Echo {common.fmt(raw.get('ultrasonic_echo_time_us'), 0, ' us')} · corrected {common.fmt(proc.get('ultrasonic_corrected_m'), 3, ' m')}" if u_ok else "Invalid / missing", "tone": "ok" if u_ok else "warn"},
        {"label": "Pitch", "value": common.fmt(proc.get("pitch_deg"), 2), "unit": "deg", "sub": f"Roll {common.fmt(proc.get('roll_deg'), 2, ' deg')}" if mpu_ok else "MPU6050 invalid", "tone": "ok" if mpu_ok else "warn"},
        {"label": "Vertical clearance", "value": common.fmt(proc.get("tilt_tof_m"), 3), "unit": "m", "sub": "Tilt-corrected TOF400F", "tone": "info"},
        {"label": "Sensor disagreement", "value": common.fmt(proc.get("sensor_abs_diff_m"), 1, scale=1000.0), "unit": "mm", "sub": f"{common.fmt(proc.get('sensor_pct_diff'), 2, ' %')} relative to TOF", "tone": "warn" if (proc.get("sensor_abs_diff_m") or 0) > config.DISAGREEMENT_WARN_M else "ok"},
        {"label": "Last packet", "value": f"#{int(raw['sequence_no'])}", "sub": f"Status: {'VALID' if bool(proc.get('is_valid')) else 'FLAGGED'} · t = {common.fmt(proc.get('time_s'), 2, ' s')}", "tone": "ok" if bool(proc.get("is_valid")) else "warn"},
    ]


def _recent_table(raw_df: pd.DataFrame, proc_df: pd.DataFrame) -> pd.DataFrame:
    tail_raw = raw_df.tail(12).copy()
    tail_proc = proc_df.tail(12).copy()
    flags_by_seq = {int(r["sequence_no"]): ", ".join(config.FLAG_LABELS.get(f, f) for f in parse_flags(r["quality_flags"])) for _, r in tail_proc.iterrows()}
    out = pd.DataFrame(
        {
            "Sequence": tail_raw["sequence_no"].astype(int),
            "Time (s)": tail_proc["time_s"].round(2).to_numpy(),
            "TOF (mm)": tail_raw["tof_distance_mm"].to_numpy(),
            "TOF status": tail_raw["tof_status"].to_numpy(),
            "Ultrasonic (cm)": tail_raw["ultrasonic_distance_cm"].to_numpy(),
            "Echo (us)": tail_raw["ultrasonic_echo_time_us"].to_numpy(),
            "US status": tail_raw["ultrasonic_status"].to_numpy(),
            "Pitch (deg)": tail_proc["pitch_deg"].round(2).to_numpy(),
            "Roll (deg)": tail_proc["roll_deg"].round(2).to_numpy(),
            "Valid": tail_proc["is_valid"].astype(bool).to_numpy(),
        }
    )
    out["Flags"] = [flags_by_seq.get(int(s), "") for s in tail_raw["sequence_no"]]
    return out


def render(db: Database) -> None:
    rt = get_runtime()
    survey = common.get_active_survey(db)
    common.page_header(
        "Live Sensor Monitoring",
        "Real-time TOF400F, HC-SR04 and MPU6050 readings with per-packet validity. Auto-refreshes while a feed or MQTT stream is active.",
        common.survey_badges(survey),
    )
    common.show_flash()
    if survey is None:
        st.info("No survey selected. Create one in **Survey Management**.")
        return
    sid = survey["survey_id"]
    common.simulated_notice(survey)

    # ---- Controls --------------------------------------------------------
    c1, c2, c3, c4 = st.columns([0.9, 1.1, 1.3, 1.1])
    with c1:
        refresh_label = st.selectbox("Dashboard refresh", ["2 s", "1 s", "5 s", "Manual"], index=0, key="live_refresh")
    with c2:
        feed_interval = st.selectbox("Simulated feed pacing", [0.15, 0.3, 0.5, 1.0], index=1, format_func=lambda v: f"{v:.2f} s / packet", key="live_feed_interval")
    with c3:
        include_faults = st.checkbox("Inject simulated faults", value=False, key="live_feed_faults", help="Adds synthetic invalid readings, one outlier and sequence gaps (SIMULATED only).")
    with c4:
        st.caption("Simulated feed only works on an empty survey with status RUNNING. Create/start one in Survey Management.")

    b1, b2, b3 = st.columns([1.0, 1.0, 2.2])
    with b1:
        start_clicked = st.button("Start simulated feed", width="stretch", key="live_start_sim")
    with b2:
        stop_clicked = st.button("Stop simulated feed", width="stretch", key="live_stop_sim")
    with b3:
        sim_now = rt.simulation_status()
        mqtt_now = rt.mqtt_status()
        sim_txt = (
            f"running: {sim_now.get('sent', 0)}/{sim_now.get('total', 0)} packets (SIMULATED)"
            if sim_now.get("running")
            else (f"error: {sim_now.get('error')}" if sim_now.get("error") else "idle")
        )
        mqtt_txt = f"connected {mqtt_now.get('host')}:{mqtt_now.get('port')}" if mqtt_now.get("connected") else ("connecting" if mqtt_now.get("running") else "listener stopped")
        st.caption(f"Simulated feed: {sim_txt}  |  MQTT: {mqtt_txt}")

    if start_clicked:
        ok, msg = rt.start_simulation(db, sid, interval_s=float(feed_interval), include_faults=bool(include_faults))
        common.set_flash("success" if ok else "warning", msg)
        st.rerun()
    if stop_clicked:
        ok, msg = rt.stop_simulation()
        common.set_flash("success" if ok else "info", msg)
        st.rerun()

    run_every = None if refresh_label == "Manual" else float(refresh_label.split()[0])

    @st.fragment(run_every=run_every)
    def live_body() -> None:
        raw_df = db.fetch_raw_df(sid)
        proc_df = db.fetch_processed_df(sid)
        sim_status = rt.simulation_status()
        if sim_status.get("running"):
            st.caption(
                f"SIMULATED live feed running for {sim_status.get('survey_id')}: {sim_status.get('sent', 0)} of {sim_status.get('total', 0)} packets sent."
            )
        if sim_status.get("error"):
            st.error(f"Simulated feed error: {sim_status.get('error')}")
        if len(raw_df) == 0 or len(proc_df) == 0:
            st.info(
                "No telemetry received for this survey yet. Start the survey in **Survey Management**, then click "
                "**Start simulated feed** above to inject clearly-labelled SIMULATED packets, or connect the ESP32 MQTT stream."
            )
            return

        common.render_kpis(_latest_cards(raw_df, proc_df), per_row=3)

        # Connection / freshness strip
        now = datetime.now(timezone.utc)
        received = common.parse_iso_utc(raw_df.iloc[-1].get("received_at"))
        age = (now - received).total_seconds() if received is not None else None
        age_txt = "unknown" if age is None else f"{age:.1f} s ago"
        last = proc_df.iloc[-1]
        cols = st.columns(4)
        tiles = [
            common.status_tile_html("TOF400F", "ok" if pd.notna(last.get("tof_corrected_m")) else "warn", f"Latest packet {age_txt}", state_text="Valid" if pd.notna(last.get("tof_corrected_m")) else "Flagged"),
            common.status_tile_html("HC-SR04", "ok" if pd.notna(last.get("ultrasonic_corrected_m")) else "warn", f"Latest packet {age_txt}", state_text="Valid" if pd.notna(last.get("ultrasonic_corrected_m")) else "Flagged"),
            common.status_tile_html("MPU6050", "ok" if pd.notna(last.get("pitch_deg")) else "warn", f"Latest packet {age_txt}", state_text="Valid" if pd.notna(last.get("pitch_deg")) else "Flagged"),
            common.status_tile_html("Packets stored", "ok", f"{len(raw_df)} received · latest seq {int(raw_df.iloc[-1]['sequence_no'])}", state_text="Recording" if sim_status.get("running") or survey.get("status") == "running" else "Saved"),
        ]
        for col, tile in zip(cols, tiles):
            with col:
                st.markdown(tile, unsafe_allow_html=True)

        recent = proc_df.tail(90)
        st.markdown("")
        row1 = st.columns(2)
        with row1[0]:
            common.show_plot(charts.distance_chart(recent, "time_s", "Elapsed survey time (s)", "Recent ground distance - TOF400F vs HC-SR04"), key="live_dist")
        with row1[1]:
            common.show_plot(charts.orientation_chart(recent, "time_s", "Elapsed survey time (s)", title="Recent rover orientation - pitch and roll"), key="live_orient")
        row2 = st.columns(2)
        with row2[0]:
            common.show_plot(charts.accel_chart(recent, "time_s", "Elapsed survey time (s)"), key="live_accel")
        with row2[1]:
            common.show_plot(charts.gyro_chart(recent, "time_s", "Elapsed survey time (s)"), key="live_gyro")

        common.section("Latest raw packets", "Most recent 12 packets exactly as stored in raw_sensor_readings (raw values before calibration).")
        common.df_table(_recent_table(raw_df, proc_df))

    live_body()
    if refresh_label == "Manual":
        if st.button("Refresh now", key="live_refresh_now"):
            st.rerun()

    common.limitations_expander()
