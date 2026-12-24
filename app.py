"""ACSSLS Phase 1 - Streamlit survey console entry point.

Run locally:
    streamlit run app.py
"""
from __future__ import annotations

import logging

import streamlit as st

from acssls import config
from acssls.database import Database
from acssls.runtime import get_runtime
from acssls.ui import (
    calibration_page,
    common,
    data_analysis,
    distance_analysis,
    ground_clearance,
    home,
    imu_monitor,
    live_monitor,
    reports_page,
    survey_management,
)

logger = logging.getLogger("acssls.app")

PAGE_RENDERERS = {
    "Home Dashboard": home.render,
    "Live Sensor Monitoring": live_monitor.render,
    "Distance Sensor Analysis": distance_analysis.render,
    "IMU Monitoring": imu_monitor.render,
    "Ground-Clearance Analysis": ground_clearance.render,
    "Calibration": calibration_page.render,
    "Data Analysis": data_analysis.render,
    "Survey Management": survey_management.render,
    "Reports": reports_page.render,
}

st.set_page_config(
    page_title="ACSSLS Survey Console",
    page_icon=":material/sensors:",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource(show_spinner=False)
def _get_database(db_path: str) -> Database:
    return Database(db_path)


def _sidebar(db: Database) -> str:
    rt = get_runtime()
    with st.sidebar:
        st.markdown(
            '<div class="ac-brand"><div class="ac-brand-title">ACSSLS</div>'
            '<div class="ac-brand-sub">Automated Cable Sag &amp; Span-Level Surveying System<br/>'
            f'Phase 1 · Survey Console v{__import__("acssls").__version__}</div></div>',
            unsafe_allow_html=True,
        )
        st.markdown('<div class="ac-side-label">Navigation</div>', unsafe_allow_html=True)
        if st.session_state.get("nav_page") not in config.PAGES:
            st.session_state["nav_page"] = config.PAGES[0]
        page = st.radio("Navigation", options=config.PAGES, key="nav_page", label_visibility="collapsed")

        st.markdown('<div class="ac-side-divider"></div>', unsafe_allow_html=True)
        st.markdown('<div class="ac-side-label">Active survey</div>', unsafe_allow_html=True)
        surveys = db.list_surveys()
        ids = [s["survey_id"] for s in surveys]
        if not ids:
            st.session_state.pop("active_survey_id", None)
            st.session_state.pop("sidebar_survey_select", None)
            st.caption("No surveys yet. Open Survey Management to create one or generate the simulated sample dataset.")
        else:
            pending = st.session_state.pop("_pending_survey_select", None)
            if pending in ids:
                st.session_state["sidebar_survey_select"] = pending
            if st.session_state.get("sidebar_survey_select") not in ids:
                active = st.session_state.get("active_survey_id")
                st.session_state["sidebar_survey_select"] = active if active in ids else (db.default_survey_id() or ids[0])
            by_id = {s["survey_id"]: s for s in surveys}
            chosen = st.selectbox(
                "Active survey",
                options=ids,
                format_func=lambda sid: f"{sid} · {by_id[sid]['status'].upper()} · {'SIMULATED' if by_id[sid].get('is_simulated') else 'field'}",
                key="sidebar_survey_select",
                label_visibility="collapsed",
            )
            st.session_state["active_survey_id"] = chosen

        st.markdown('<div class="ac-side-divider"></div>', unsafe_allow_html=True)
        st.markdown('<div class="ac-side-label">Live services</div>', unsafe_allow_html=True)
        mqtt = rt.mqtt_status()
        sim = rt.simulation_status()
        if mqtt.get("connected"):
            mqtt_tile = common.status_tile_html("MQTT broker", "ok", f"{mqtt.get('host')}:{mqtt.get('port')}", state_text="Connected")
        elif mqtt.get("running"):
            mqtt_tile = common.status_tile_html("MQTT broker", "warn", f"{mqtt.get('host')}:{mqtt.get('port')}", state_text="Connecting")
        else:
            mqtt_tile = common.status_tile_html("MQTT broker", "off", "listener stopped", state_text="Stopped")
        if sim.get("running"):
            sim_tile = common.status_tile_html("Simulated feed", "warn", f"{sim.get('survey_id')} · {sim.get('sent', 0)}/{sim.get('total', 0)}", state_text="SIMULATED live")
        elif sim.get("error"):
            sim_tile = common.status_tile_html("Simulated feed", "err", str(sim.get("error"))[:60], state_text="Error")
        else:
            sim_tile = common.status_tile_html("Simulated feed", "off", "idle", state_text="Idle")
        st.markdown(mqtt_tile + sim_tile, unsafe_allow_html=True)

        st.markdown('<div class="ac-side-divider"></div>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="ac-foot"><b>Phase 1 limitations</b><br/>Three sensors only: TOF400F, HC-SR04, MPU6050. '
            "No GPS/encoder; no absolute position, absolute elevation, cable sag or cable geometry. "
            "Manual stations are operator inputs. The app does not replace rover safety controls.<br/>"
            f"Database: {db.path.name}</div>",
            unsafe_allow_html=True,
        )
    return page


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    common.inject_css()
    db = _get_database(str(config.db_path()))
    config.ensure_dirs()
    page = _sidebar(db)
    renderer = PAGE_RENDERERS.get(page)
    if renderer is None:
        st.error(f"Unknown page '{page}'.")
        return
    try:
        renderer(db)
    except Exception as exc:  # keep the console usable and surface the error
        logger.exception("Page '%s' failed", page)
        st.error(f"The page '{page}' failed to render: {exc}")
        with st.expander("Error details"):
            st.exception(exc)


main()
