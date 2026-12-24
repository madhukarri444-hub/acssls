"""Page 8 - Survey Management."""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from .. import config
from ..database import Database
from ..runtime import get_runtime
from ..sample_data import ensure_sample_calibration, generate_sample_dataset
from . import common

_ACTION_LABELS = {
    "running": ("Start survey", "primary"),
    "paused": ("Pause survey", "secondary"),
    "completed": ("Complete survey", "secondary"),
}
_STATUS_TONE = {"planned": "neutral", "running": "info", "paused": "warn", "completed": "ok"}


def _suggest_id(db: Database, prefix: str = "ACSSLS-SURV") -> str:
    existing = {s["survey_id"] for s in db.list_surveys()}
    n = 1
    while f"{prefix}-{n:03d}" in existing:
        n += 1
    return f"{prefix}-{n:03d}"


def _init_state(db: Database) -> None:
    st.session_state.setdefault("mgmt_new_id", _suggest_id(db))
    st.session_state.setdefault("mgmt_new_location", "")
    st.session_state.setdefault("mgmt_new_operator", "")
    st.session_state.setdefault("mgmt_new_span", float(config.NOMINAL_SPAN_M))
    st.session_state.setdefault("mgmt_new_start", 0.0)
    st.session_state.setdefault("mgmt_new_end", float(config.NOMINAL_SPAN_M))
    st.session_state.setdefault("mgmt_new_interval", float(config.DEFAULT_SAMPLING_INTERVAL_S))
    st.session_state.setdefault("mgmt_new_ref_height", 0.0)
    st.session_state.setdefault("mgmt_new_temp", float(config.DEFAULT_TEMPERATURE_C))
    st.session_state.setdefault("mgmt_new_tof_mount", "Downward")
    st.session_state.setdefault("mgmt_new_us_mount", "Downward")
    st.session_state.setdefault("mgmt_new_simulated", False)
    st.session_state.setdefault("mgmt_new_notes", "")
    active = db.get_active_calibration()
    if st.session_state.get("mgmt_new_calibration_id") is None:
        st.session_state["mgmt_new_calibration_id"] = active.id


def _create_form(db: Database) -> None:
    common.section("Create survey", "Operator-entered survey metadata. Status starts as PLANNED; start it explicitly to record data.")
    cals = db.list_calibrations()
    cal_labels = {c["id"]: f"#{c['id']} · {c['name']}" + (" (active)" if c["is_active"] else "") for c in cals}
    if st.session_state.get("mgmt_new_calibration_id") not in cal_labels:
        st.session_state["mgmt_new_calibration_id"] = cals[0]["id"] if cals else None

    with st.form("create_survey_form"):
        r1 = st.columns(3)
        with r1[0]:
            survey_id = st.text_input("Survey ID (unique)", key="mgmt_new_id", help="Letters, digits, dashes and underscores are recommended.")
        with r1[1]:
            location = st.text_input("Location / site", key="mgmt_new_location", placeholder="e.g. Test Site A / Span 3")
        with r1[2]:
            operator_id = st.text_input("Operator ID", key="mgmt_new_operator", placeholder="e.g. OP-07")

        r2 = st.columns(5)
        with r2[0]:
            span = st.number_input("Nominal span length (m)", min_value=0.1, max_value=5000.0, step=1.0, format="%.2f", key="mgmt_new_span")
        with r2[1]:
            start = st.number_input("Start station (m)", min_value=-1000.0, max_value=5000.0, step=0.5, format="%.1f", key="mgmt_new_start")
        with r2[2]:
            end = st.number_input("End station (m)", min_value=-999.0, max_value=5000.0, step=0.5, format="%.1f", key="mgmt_new_end")
        with r2[3]:
            interval = st.number_input("Target sampling interval (s)", min_value=0.01, max_value=60.0, step=0.05, format="%.2f", key="mgmt_new_interval")
        with r2[4]:
            ref_height = st.number_input(
                "Reference sensor height (m)",
                min_value=0.0,
                max_value=10.0,
                step=0.01,
                format="%.2f",
                key="mgmt_new_ref_height",
                help="Independently measured height of the sensors above a known reference. Enter 0 if not measured; the survey then reports relative ground clearance only.",
            )

        r3 = st.columns(4)
        with r3[0]:
            temp = st.number_input("Reference air temperature (degC)", min_value=-40.0, max_value=80.0, step=0.5, format="%.1f", key="mgmt_new_temp", help="Assumed constant temperature for the HC-SR04 sound-speed equation (no temperature sensor is installed).")
        with r3[1]:
            tof_mount = st.selectbox("TOF400F mounting", ["Downward", "Forward", "Backward"], key="mgmt_new_tof_mount")
        with r3[2]:
            us_mount = st.selectbox("HC-SR04 mounting", ["Downward", "Forward", "Backward"], key="mgmt_new_us_mount")
        with r3[3]:
            cal_choice = st.selectbox("Calibration record", options=list(cal_labels.keys()), format_func=lambda v: cal_labels[v], key="mgmt_new_calibration_id")

        r4 = st.columns([3.0, 1.0])
        with r4[0]:
            notes = st.text_input("Notes", key="mgmt_new_notes", placeholder="Weather, surface condition, crew notes")
        with r4[1]:
            st.write("")
            is_simulated = st.checkbox("SIMULATED survey", key="mgmt_new_simulated", help="Tick only for synthetic/demo surveys. Reports and views are clearly marked SIMULATED.")

        submitted = st.form_submit_button("Create survey", type="primary")
        if submitted:
            payload: dict[str, Any] = {
                "survey_id": survey_id,
                "location": location,
                "operator_id": operator_id,
                "notes": notes,
                "span_length_m": float(span),
                "start_station_m": float(start),
                "end_station_m": float(end),
                "target_sampling_interval_s": float(interval),
                "reference_sensor_height_m": None if float(ref_height) == 0.0 else float(ref_height),
                "reference_temperature_c": float(temp),
                "tof_mounting": tof_mount,
                "ultrasonic_mounting": us_mount,
                "calibration_id": int(cal_choice) if cal_choice is not None else None,
                "is_simulated": bool(is_simulated),
            }
            try:
                new_id = db.create_survey(payload)
            except ValueError as exc:
                st.error(f"Survey not created: {exc}")
            else:
                common.set_active_survey(new_id)
                st.session_state["mgmt_new_id"] = _suggest_id(db)
                common.set_flash("success", f"Survey '{new_id}' created with status PLANNED" + (" [SIMULATED]" if is_simulated else "") + ".")
                st.rerun()


def _sessions_table(db: Database, survey: dict[str, Any] | None) -> None:
    common.section("Survey sessions", "Select a survey to make it the active survey used by every analysis page.")
    surveys = db.list_surveys()
    if not surveys:
        st.caption("No surveys yet. Create one above or generate the simulated sample surveys below.")
        return
    rows = []
    for s in surveys:
        rows.append(
            {
                "Survey ID": s["survey_id"],
                "Status": str(s["status"]).upper(),
                "Data": "SIMULATED" if s.get("is_simulated") else "field",
                "Location": s.get("location") or "-",
                "Operator": s.get("operator_id") or "-",
                "Readings": s.get("reading_count", 0),
                "Processed": s.get("processed_count", 0),
                "Span (m)": s.get("span_length_m"),
                "Created (UTC)": s.get("created_at"),
                "Started (UTC)": s.get("started_at") or "-",
                "Ended (UTC)": s.get("ended_at") or "-",
            }
        )
    common.df_table(pd.DataFrame(rows))

    options = [s["survey_id"] for s in surveys]
    active_sid = survey["survey_id"] if survey else options[0]
    if st.session_state.get("mgmt_open_select") not in options:
        st.session_state["mgmt_open_select"] = active_sid if active_sid in options else options[0]
    by_id = {s["survey_id"]: s for s in surveys}
    o1, o2 = st.columns([3.2, 1.0])
    with o1:
        st.selectbox(
            "Open survey as active",
            options=options,
            format_func=lambda v: f"{v} · {by_id[v]['status'].upper()} · {'SIMULATED' if by_id[v].get('is_simulated') else 'field'} · {by_id[v].get('reading_count', 0)} readings",
            key="mgmt_open_select",
        )
    with o2:
        st.write("")
        if st.button("Open selected survey", width="stretch", key="mgmt_open_btn"):
            chosen = st.session_state["mgmt_open_select"]
            common.set_active_survey(chosen)
            common.set_flash("info", f"Active survey set to '{chosen}'.")
            st.rerun()


def _lifecycle_section(db: Database, survey: dict[str, Any]) -> None:
    rt = get_runtime()
    sid = survey["survey_id"]
    status = str(survey["status"])
    common.section("Survey lifecycle", "planned -> running <-> paused -> completed. Starting a survey allows telemetry ingestion; completed surveys are read-only.")
    st.markdown(
        f'<div class="ac-caption">Active survey: <b>{sid}</b> &nbsp; {common.badge(status.upper(), _STATUS_TONE.get(status, "neutral"))}'
        + (" &nbsp; " + common.badge("SIMULATED DATA", "sim") if survey.get("is_simulated") else "")
        + "</div>",
        unsafe_allow_html=True,
    )
    targets = [t for t in config.SURVEY_STATUSES if t in config.SURVEY_TRANSITIONS.get(status, set())]
    if not targets:
        st.caption("This survey is completed. Status changes are not permitted; all pages remain available for analysis and reporting.")
        return
    cols = st.columns(len(targets) + 2)
    for i, target in enumerate(targets):
        label, kind = _ACTION_LABELS[target]
        with cols[i]:
            if st.button(label, key=f"mgmt_status_{target}", type=kind, width="stretch"):
                sim = rt.simulation_status()
                if sim.get("running") and sim.get("survey_id") == sid and target != "running":
                    rt.stop_simulation()
                try:
                    db.set_survey_status(sid, target, source="app")
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    msg = f"Survey '{sid}' status changed to {target.upper()}."
                    if target == "running" and db.count_raw(sid) == 0:
                        msg += " You can now launch the simulated feed on Live Sensor Monitoring or start the MQTT listener."
                    common.set_flash("success", msg)
                    st.rerun()
    with cols[len(targets)]:
        st.caption(f"Readings: {survey.get('reading_count', db.count_raw(sid))}")
    with cols[len(targets) + 1]:
        st.caption(f"Started: {(survey.get('started_at') or '-')[:19]}")


def _station_marks_section(db: Database, survey: dict[str, Any]) -> None:
    sid = survey["survey_id"]
    start = float(survey.get("start_station_m") or 0.0)
    marks = db.list_station_marks(sid)
    common.section(
        "Manual station marks",
        "There is no encoder or GPS. Stations are independent tape-measured operator inputs tied to a packet sequence number. Stations are linearly interpolated between marks and never extrapolated.",
    )
    m1, m2, m3, m4 = st.columns([1.0, 1.2, 1.8, 1.0])
    with m1:
        seq = st.number_input("Packet sequence number", min_value=0, max_value=10_000_000, step=1, value=0, format="%d", key="mgmt_mark_seq")
    with m2:
        station = st.number_input("Measured station (m)", min_value=-1000.0, max_value=10000.0, step=0.1, value=float(start), format="%.2f", key="mgmt_mark_station")
    with m3:
        note = st.text_input("Mark note", key="mgmt_mark_note", placeholder="e.g. tape at tower leg / first pole")
    with m4:
        st.write("")
        if st.button("Add station mark", key="mgmt_mark_add", width="stretch"):
            try:
                mark_id = db.add_station_mark(sid, int(seq), float(station), note=note, is_simulated=bool(survey.get("is_simulated")), source="operator")
            except ValueError as exc:
                st.error(str(exc))
            else:
                common.set_flash("success", f"Station mark #{mark_id} added: sequence {int(seq)} -> {float(station):.2f} m. Processed readings refresh automatically.")
                st.rerun()

    if marks:
        mark_df = pd.DataFrame(
            [
                {
                    "Mark ID": m.get("id"),
                    "Sequence": m.get("sequence_no"),
                    "Station (m)": m.get("station_m"),
                    "Note": m.get("note") or "",
                    "Source": "SIMULATED" if m.get("is_simulated") else (m.get("source") or "operator"),
                    "Recorded (UTC)": m.get("recorded_at"),
                }
                for m in marks
            ]
        )
        common.df_table(mark_df)
        d1, d2 = st.columns([2.6, 1.0])
        options = [int(m["id"]) for m in marks]
        with d1:
            if st.session_state.get("mgmt_mark_delete") not in options:
                st.session_state["mgmt_mark_delete"] = options[0]
            mark_labels = {int(m["id"]): f"#{m['id']} · seq {m['sequence_no']} -> {m['station_m']} m" for m in marks}
            st.selectbox("Mark to remove", options=options, format_func=lambda v: mark_labels[v], key="mgmt_mark_delete")
        with d2:
            st.write("")
            if st.button("Delete mark", key="mgmt_mark_delete_btn", width="stretch"):
                target_id = st.session_state["mgmt_mark_delete"]
                if db.delete_station_mark(int(target_id)):
                    common.set_flash("success", f"Station mark #{target_id} deleted; station assignments refreshed.")
                else:
                    common.set_flash("warning", f"Station mark #{target_id} was not found.")
                st.rerun()
    else:
        st.caption("No station marks recorded for this survey. Plots default to elapsed survey time until marks are added.")


def _simulation_tools(db: Database) -> None:
    common.section("Simulated data tools (SIMULATED)", "All generated data is synthetic, calibration-aware and permanently tagged SIMULATED. It must never be presented as a real survey.")
    t1, t2 = st.columns(2)
    with t1:
        st.markdown("**Completed sample dataset**")
        st.caption("Creates ACSSLS-SIM-001 and ACSSLS-SIM-002 with injected faults (invalid readings, timeout, outlier, sequence gaps) and simulated manual station marks every 2 m. Idempotent.")
        if st.button("Generate simulated sample surveys", key="mgmt_gen_samples", width="stretch"):
            ids = generate_sample_dataset(db)
            common.set_active_survey(ids[0])
            common.set_flash("success", f"SIMULATED sample surveys ready: {', '.join(ids)}. Every reading is marked SIMULATED.")
            st.rerun()
    with t2:
        st.markdown("**Empty live-demo survey**")
        st.caption("Creates a PLANNED SIMULATED survey with no readings so you can Start it and stream the simulated live feed on Live Sensor Monitoring.")
        if st.button("Create planned SIMULATED live-demo survey", key="mgmt_live_demo_survey", width="stretch"):
            try:
                ensure_sample_calibration(db)
                new_id = _suggest_id(db, "ACSSLS-LIVE")
                db.create_survey(
                    {
                        "survey_id": new_id,
                        "location": "Live demo bench (SIMULATED)",
                        "operator_id": "SIMULATOR",
                        "notes": "Empty survey reserved for the simulated live feed. SIMULATED data only.",
                        "span_length_m": float(config.NOMINAL_SPAN_M),
                        "start_station_m": 0.0,
                        "end_station_m": float(config.NOMINAL_SPAN_M),
                        "target_sampling_interval_s": float(config.DEFAULT_SAMPLING_INTERVAL_S),
                        "reference_sensor_height_m": 0.30,
                        "reference_temperature_c": float(config.DEFAULT_TEMPERATURE_C),
                        "tof_mounting": "Downward",
                        "ultrasonic_mounting": "Downward",
                        "is_simulated": True,
                    }
                )
                db.set_survey_status(new_id, "running", source="simulation")
            except ValueError as exc:
                st.error(f"Could not create live-demo survey: {exc}")
            else:
                common.set_active_survey(new_id)
                common.set_flash("success", f"SIMULATED live-demo survey '{new_id}' created and started (RUNNING, empty). Open Live Sensor Monitoring and click 'Start simulated feed'.")
                st.rerun()


def _mqtt_section(db: Database) -> None:
    rt = get_runtime()
    common.section("Live data source: MQTT listener", "Subscribes the backend to the ESP32 telemetry topic and ingests packets into SQLite. Requires a running Mosquitto broker on the Raspberry Pi or LAN.")
    status = rt.mqtt_status()
    if status.get("connected"):
        common.banner(f"MQTT listener connected to <b>{status.get('host')}:{status.get('port')}</b>, subscribed to {config.MQTT_TOPIC_TELEMETRY} and {config.MQTT_TOPIC_STATUS}.", "info")
    elif status.get("running"):
        common.banner(f"MQTT listener is running and attempting to connect to <b>{status.get('host')}:{status.get('port')}</b> (auto-reconnect active).", "warn")
    else:
        st.caption("MQTT listener is stopped. For headless operation run: `python -m acssls.mqtt_bridge --host <broker-ip> --port 1883`")
    cols = st.columns([1.4, 0.8, 1.0, 1.0, 1.0, 1.1])
    with cols[0]:
        host = st.text_input("Broker host", value=str(status.get("host") or config.MQTT_HOST), key="mgmt_mqtt_host")
    with cols[1]:
        port = st.number_input("Port", min_value=1, max_value=65535, value=int(status.get("port") or config.MQTT_PORT), step=1, key="mgmt_mqtt_port")
    with cols[2]:
        username = st.text_input("Username (optional)", value="", key="mgmt_mqtt_user")
    with cols[3]:
        password = st.text_input("Password (optional)", value="", type="password", key="mgmt_mqtt_pass")
    with cols[4]:
        st.write("")
        if st.button("Start listener", key="mgmt_mqtt_start", width="stretch"):
            ok, msg = rt.start_mqtt(db, host.strip() or config.MQTT_HOST, int(port), username=username or None, password=password or None)
            common.set_flash("success" if ok else "warning", msg)
            st.rerun()
    with cols[5]:
        st.write("")
        if st.button("Stop listener", key="mgmt_mqtt_stop", width="stretch"):
            ok, msg = rt.stop_mqtt()
            common.set_flash("success" if ok else "info", msg)
            st.rerun()

    sim = rt.simulation_status()
    if sim.get("running"):
        common.banner(
            f"Simulated live feed running for <b>{sim.get('survey_id')}</b> (SIMULATED): {sim.get('sent', 0)} of {sim.get('total', 0)} packets sent. Stop it from Live Sensor Monitoring.",
            "sim",
        )

    with st.expander("Publish a survey command to the rover (MQTT)"):
        st.caption(f"Publishes to `{config.MQTT_TOPIC_COMMANDS}`. The Phase 1 app does not replace rover safety controls; commands are advisory notifications only.")
        c1, c2, c3 = st.columns([1.2, 1.4, 1.0])
        commands = ["start", "pause", "resume", "stop", "calibrate_mpu", "ping"]
        with c1:
            cmd = st.selectbox("Command", commands, key="mgmt_cmd")
        with c2:
            surveys = [s["survey_id"] for s in db.list_surveys()]
            if st.session_state.get("mgmt_cmd_survey") not in surveys:
                st.session_state["mgmt_cmd_survey"] = surveys[0] if surveys else None
            cmd_sid = st.selectbox("Survey ID", options=surveys, key="mgmt_cmd_survey") if surveys else None
        with c3:
            st.write("")
            if st.button("Publish command", key="mgmt_cmd_publish", width="stretch"):
                if not rt.mqtt_status().get("connected"):
                    st.warning("MQTT listener is not connected. Start it above or run the mqtt_bridge CLI, and verify Mosquitto is running.")
                elif rt.publish_command(cmd, cmd_sid):
                    st.success(f"Published command '{cmd}' for survey '{cmd_sid}' to {config.MQTT_TOPIC_COMMANDS}.")
                else:
                    st.error("Publish failed. Check the MQTT connection and broker logs.")


def render(db: Database) -> None:
    _init_state(db)
    survey = common.get_active_survey(db)
    common.page_header(
        "Survey Management",
        "Create and open surveys, control survey lifecycle, enter manual station marks, and manage simulated or MQTT data sources.",
        common.survey_badges(survey),
    )
    common.show_flash()
    common.simulated_notice(survey)

    _sessions_table(db, survey)
    st.markdown("")
    if survey is not None:
        _lifecycle_section(db, survey)
        st.markdown("")
        _station_marks_section(db, survey)
    st.markdown("")
    _create_form(db)
    st.markdown("")
    _simulation_tools(db)
    st.markdown("")
    _mqtt_section(db)
    common.limitations_expander()
