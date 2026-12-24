"""Page 1 - Home Dashboard."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pandas as pd
import streamlit as st

from .. import config
from ..analytics import quality_summary, survey_progress
from ..database import Database
from ..runtime import get_runtime
from ..sample_data import generate_sample_dataset
from . import common


def _pipeline_html() -> str:
    boxes = [
        ("Sensors", "TOF400F + HC-SR04 + MPU6050"),
        ("ESP32", "Read, timestamp, validate"),
        ("Wi-Fi / MQTT", "acssls/v1/rover/telemetry"),
        ("Raspberry Pi 4", "Python backend + SQLite"),
        ("Streamlit app", "Dashboard, graphs, calibration"),
        ("Reports", "PDF / CSV export"),
    ]
    parts: list[str] = []
    for i, (title, sub) in enumerate(boxes):
        if i:
            parts.append('<span class="ac-pipe-arrow">&#8594;</span>')
        parts.append(f'<div class="ac-pipe-box"><b>{title}</b>{sub}</div>')
    return '<div class="ac-pipe">' + "".join(parts) + "</div>"


def _render_architecture() -> None:
    common.section("System architecture", "Ground truth data path for ACSSLS Phase 1. Only the three specified sensors are used.")
    st.markdown(_pipeline_html(), unsafe_allow_html=True)
    svg = common.architecture_svg_data_uri()
    if svg:
        with st.expander("View full architecture diagram"):
            st.markdown(
                f'<img src="{svg}" alt="ACSSLS system architecture diagram" style="width:100%; border-radius:10px; border:1px solid rgba(148,163,184,0.2);"/>',
                unsafe_allow_html=True,
            )


def _sensor_tiles(survey: dict[str, Any], raw_df: pd.DataFrame, proc_df: pd.DataFrame) -> list[str]:
    if len(raw_df) == 0:
        return [common.status_tile_html(name, "off", "No telemetry") for name in ("TOF400F", "HC-SR04", "MPU6050")]
    latest_raw = raw_df.iloc[-1]
    latest = proc_df.iloc[-1] if len(proc_df) else None
    running = survey.get("status") == "running"
    now = datetime.now(timezone.utc)
    received = common.parse_iso_utc(latest_raw.get("received_at"))
    age = (now - received).total_seconds() if received is not None else None
    fresh = age is not None and age <= config.SENSOR_OFFLINE_AFTER_S
    tiles: list[str] = []
    checks = [
        ("TOF400F", latest is not None and pd.notna(latest.get("tof_corrected_m")), "TOF corrected distance missing/invalid"),
        ("HC-SR04", latest is not None and pd.notna(latest.get("ultrasonic_corrected_m")), "Ultrasonic corrected distance missing/invalid"),
        ("MPU6050", latest is not None and pd.notna(latest.get("pitch_deg")), "MPU orientation missing/invalid"),
    ]
    for name, valid, invalid_detail in checks:
        if running:
            if fresh:
                tiles.append(common.status_tile_html(name, "ok" if valid else "warn", "streaming" if valid else "latest reading flagged", state_text="Online" if valid else "Degraded"))
            else:
                tiles.append(common.status_tile_html(name, "err", f"stale {age:.0f} s" if age is not None else "no data", state_text="Offline"))
        else:
            if valid:
                tiles.append(common.status_tile_html(name, "ok", "last reading valid", state_text="Data valid"))
            else:
                tiles.append(common.status_tile_html(name, "err", invalid_detail, state_text="Invalid"))
    return tiles


def _render_onboarding(db: Database) -> None:
    common.banner(
        "No surveys exist yet. Create a survey in <b>Survey Management</b>, or generate the clearly-labelled "
        "<b>SIMULATED</b> sample dataset to explore every page immediately.",
        "info",
    )
    st.markdown(
        "**Quick start**\n"
        "1. Open **Survey Management** and either create a survey or click *Generate simulated sample surveys*.\n"
        "2. Start a running survey and launch the **simulated live feed** on *Live Sensor Monitoring* to watch real-time updates.\n"
        "3. Explore distance analysis, IMU monitoring, ground-clearance profiles, calibration and data quality.\n"
        "4. Download the PDF survey report and raw/processed CSV files from **Reports**.\n"
    )
    if st.button("Generate simulated sample surveys (SIMULATED)", key="home_generate_samples"):
        ids = generate_sample_dataset(db)
        common.set_active_survey(ids[0])
        common.set_flash("success", f"Generated SIMULATED surveys: {', '.join(ids)}. All readings are synthetic and marked SIMULATED.")
        st.rerun()
    _render_architecture()
    common.limitations_expander()


def render(db: Database) -> None:
    rt = get_runtime()
    survey = common.get_active_survey(db)
    common.page_header("Home Dashboard", config.APP_TAGLINE, badges=common.survey_badges(survey))
    common.show_flash()

    if survey is None:
        _render_onboarding(db)
        return

    common.simulated_notice(survey)
    sid = survey["survey_id"]
    raw_df = db.fetch_raw_df(sid)
    proc_df = db.fetch_processed_df(sid)
    q = quality_summary(raw_df, proc_df)
    latest_raw = db.get_latest_raw(sid)
    latest_proc = proc_df.iloc[-1].to_dict() if len(proc_df) else None

    if latest_proc is None:
        common.banner("This survey has no telemetry yet. Start the survey in <b>Survey Management</b> and either ingest ESP32 MQTT packets or launch the simulated live feed.", "info")
    else:
        tof_ok = pd.notna(latest_proc.get("tof_corrected_m"))
        u_ok = pd.notna(latest_proc.get("ultrasonic_corrected_m"))
        mpu_ok = pd.notna(latest_proc.get("pitch_deg"))
        cards = [
            {
                "label": "TOF400F ground distance",
                "value": common.fmt(latest_raw.get("tof_distance_mm"), 1) if latest_raw else "-",
                "unit": "mm",
                "sub": f"Corrected: {common.fmt(latest_proc.get('tof_corrected_m'), 3, ' m')}" if tof_ok else "Invalid / missing reading",
                "tone": "ok" if tof_ok else "warn",
            },
            {
                "label": "HC-SR04 ground distance",
                "value": common.fmt(latest_raw.get("ultrasonic_distance_cm"), 1) if latest_raw else "-",
                "unit": "cm",
                "sub": f"Corrected: {common.fmt(latest_proc.get('ultrasonic_corrected_m'), 3, ' m')}" if u_ok else "Invalid / missing reading",
                "tone": "ok" if u_ok else "warn",
            },
            {
                "label": "Rover pitch / roll",
                "value": common.fmt(latest_proc.get("pitch_deg"), 2),
                "unit": "deg",
                "sub": f"Roll {common.fmt(latest_proc.get('roll_deg'), 2, ' deg')} · complementary filter" if mpu_ok else "MPU6050 reading invalid",
                "tone": "ok" if mpu_ok else "warn",
            },
            {
                "label": "Vertical ground clearance",
                "value": common.fmt(latest_proc.get("tilt_tof_m"), 3),
                "unit": "m",
                "sub": "Tilt-corrected TOF400F vertical range",
                "tone": "info",
            },
            {
                "label": "TOF vs ultrasonic disagreement",
                "value": common.fmt(latest_proc.get("sensor_abs_diff_m"), 1, scale=1000.0),
                "unit": "mm",
                "sub": "Signed E = U - TOF: " + common.fmt(latest_proc.get("sensor_diff_m"), 1, " mm", scale=1000.0),
                "tone": "warn" if (latest_proc.get("sensor_abs_diff_m") or 0) > config.DISAGREEMENT_WARN_M else "ok",
            },
            {
                "label": "Data-quality score",
                "value": common.fmt(q["quality_score"], 1),
                "unit": "/ 100",
                "sub": f"{q['valid_pct']:.1f}% valid · {q['outliers']} outlier(s) · {q['missing_packets']} missing",
                "tone": "ok" if q["quality_score"] >= 85 else ("warn" if q["quality_score"] >= 60 else "err"),
            },
        ]
        common.render_kpis(cards, per_row=3)

    # Connectivity strip
    common.section("System connectivity and sensor health")
    tiles = _sensor_tiles(survey, raw_df, proc_df)
    mqtt = rt.mqtt_status()
    sim = rt.simulation_status()
    if mqtt.get("connected"):
        mqtt_tile = common.status_tile_html("MQTT broker", "ok", f"{mqtt.get('host')}:{mqtt.get('port')}", state_text="Connected")
    elif mqtt.get("running"):
        mqtt_tile = common.status_tile_html("MQTT broker", "warn", "auto-reconnect active", state_text="Connecting")
    else:
        mqtt_tile = common.status_tile_html("MQTT broker", "off", "listener stopped", state_text="Inactive")
    if sim.get("running"):
        sim_tile = common.status_tile_html(
            "Simulated feed",
            "warn",
            f"{sim.get('sent', 0)}/{sim.get('total', 0)} packets",
            state_text="SIMULATED live",
        )
    elif sim.get("error"):
        sim_tile = common.status_tile_html("Simulated feed", "err", str(sim.get("error"))[:48], state_text="Error")
    else:
        sim_tile = common.status_tile_html("Simulated feed", "off", "idle", state_text="Inactive")
    cols = st.columns(len(tiles) + 2)
    for col, tile in zip(cols, tiles + [mqtt_tile, sim_tile]):
        with col:
            st.markdown(tile, unsafe_allow_html=True)

    # Survey status + quality/events
    left, right = st.columns([1.05, 1.0])
    with left:
        common.section("Survey status and configuration")
        prog = survey_progress(survey, proc_df)
        if prog["fraction"] is not None:
            st.progress(float(prog["fraction"]), text=prog["label"])
        else:
            st.caption(prog["label"])
        calib = db.get_calibration(survey.get("calibration_id")) or db.get_active_calibration()
        config_rows = [
            ("Survey ID", sid),
            ("Location", survey.get("location") or "-"),
            ("Operator", survey.get("operator_id") or "-"),
            ("Span / stations", f"{float(survey['span_length_m']):.2f} m span · {float(survey['start_station_m']):.1f} m to {float(survey['end_station_m']):.1f} m"),
            ("Target sampling interval", f"{float(survey['target_sampling_interval_s']):.3f} s"),
            ("Reference sensor height", f"{float(survey['reference_sensor_height_m']):.3f} m" if survey.get("reference_sensor_height_m") is not None else "Not recorded (relative profile only)"),
            ("Sensor mounting", f"TOF400F: {survey['tof_mounting']} · HC-SR04: {survey['ultrasonic_mounting']} · MPU6050: chassis"),
            ("Reference temperature", f"{float(survey['reference_temperature_c']):.1f} degC (assumption, no temperature sensor)"),
            ("Calibration", f"{calib.name} (id {calib.id if calib.id is not None else '-'})"),
            ("Station marks", f"{len(db.list_station_marks(sid))} manual operator mark(s)"),
        ]
        common.df_table(pd.DataFrame(config_rows, columns=["Parameter", "Value"]))

    with right:
        common.section("Data quality summary")
        q_cards = [
            {"label": "Packets received", "value": str(q["packets_received"]), "sub": f"Expected {q['packets_expected']} from sequence range", "tone": "info"},
            {"label": "Missing packets", "value": str(q["missing_packets"]), "sub": "Sequence gaps: " + (", ".join(str(s) for s in q["missing_sequences"]) if q["missing_sequences"] else "none"), "tone": "warn" if q["missing_packets"] else "ok"},
            {"label": "Invalid packets", "value": str(q["invalid_packets"]), "sub": f"{q['valid_pct']:.1f}% fully valid (all 3 sensors)", "tone": "warn" if q["invalid_packets"] else "ok"},
            {"label": "Outliers flagged", "value": str(q["outliers"]), "sub": "Original values preserved; flag only", "tone": "warn" if q["outliers"] else "ok"},
        ]
        common.render_kpis(q_cards, per_row=2)
        st.markdown("")
        events = db.list_events(limit=8, survey_id=sid)
        if events:
            ev_df = pd.DataFrame(
                [{"Time (UTC)": e["timestamp"], "Severity": e["severity"], "Event": e["event_type"], "Message": str(e["message"])[:110]} for e in events]
            )
            common.df_table(ev_df)
        else:
            st.caption("No system events recorded for this survey yet.")

    st.markdown("")
    _render_architecture()
    common.limitations_expander()
