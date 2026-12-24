"""Page 9 - Reports (PDF and CSV export)."""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from .. import charts
from ..analytics import has_station_data
from ..database import Database
from ..reporting import (
    build_pdf_report,
    events_csv_bytes,
    processed_csv_bytes,
    raw_csv_bytes,
    report_basename,
    safe_slug,
    summarize_survey,
)
from . import common


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_pdf(db_path_str: str, survey_id: str, stamp: str) -> bytes:
    return build_pdf_report(Database(db_path_str), survey_id)


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_csv(kind: str, db_path_str: str, survey_id: str, stamp: str) -> bytes:
    db = Database(db_path_str)
    if kind == "raw":
        return raw_csv_bytes(db, survey_id)
    if kind == "processed":
        return processed_csv_bytes(db, survey_id)
    return events_csv_bytes(db, survey_id)


def render(db: Database) -> None:
    survey = common.get_active_survey(db)
    common.page_header(
        "Reports",
        "Export the survey report (PDF) and the raw, processed and event datasets (CSV). Every export preserves timestamps, flags and the SIMULATED marking.",
        common.survey_badges(survey),
    )
    common.show_flash()
    if survey is None:
        st.info("No survey selected. Create one in **Survey Management** or generate the simulated sample dataset.")
        return
    sid = survey["survey_id"]
    common.simulated_notice(survey)

    summary = summarize_survey(db, sid)
    survey = summary["survey"]
    raw_df: pd.DataFrame = summary["raw_df"]
    proc_df: pd.DataFrame = summary["proc_df"]
    calib = summary["calibration"]
    q: dict[str, Any] = summary["quality"]
    marks = summary["marks"]
    events = summary["events"]

    if len(proc_df) == 0:
        common.banner("This survey has no telemetry yet, so analysis sections are empty. The PDF report will still document the survey configuration and quality summary.", "info")

    kpi_cards = [
        {"label": "Survey", "value": sid, "sub": f"{'SIMULATED' if survey.get('is_simulated') else 'Field'} data · {str(survey.get('status', '')).upper()}", "tone": "sim" if survey.get("is_simulated") else "info"},
        {"label": "Packets stored", "value": str(len(raw_df)), "sub": f"{q['valid_packets']} valid ({q['valid_pct']:.1f}%) · {q['invalid_packets']} invalid", "tone": "ok"},
        {"label": "Quality score", "value": common.fmt(q["quality_score"], 1), "unit": "/ 100", "sub": f"{q['missing_packets']} missing · {q['outliers']} outlier(s) · {q['disagreement_warnings']} disagreement warning(s)", "tone": "ok" if q["quality_score"] >= 85 else ("warn" if q["quality_score"] >= 60 else "err")},
        {"label": "Calibration record", "value": f"#{calib.id}", "sub": calib.name, "tone": "info"},
    ]
    common.render_kpis(kpi_cards, per_row=4)

    # ----------------------------------------------------------- export cards
    common.section("Download exports", "PDF report is generated locally on the Raspberry Pi (no internet needed). CSV files use UTF-8 with BOM for Excel compatibility.")
    stamp = f"{len(raw_df)}:{len(proc_df)}:{survey.get('updated_at')}:{len(marks)}:{db.max_sequence(sid)}"
    db_path_str = str(db.path)
    basename = report_basename(survey)
    data_tag = "_SIMULATED" if survey.get("is_simulated") else ""
    slug = safe_slug(sid)

    try:
        pdf_bytes = _cached_pdf(db_path_str, sid, stamp)
        pdf_error = None
    except Exception as exc:  # pragma: no cover - defensive UI guard
        pdf_bytes = b""
        pdf_error = str(exc)
    raw_bytes = _cached_csv("raw", db_path_str, sid, stamp)
    proc_bytes = _cached_csv("processed", db_path_str, sid, stamp)
    events_bytes = _cached_csv("events", db_path_str, sid, stamp)

    e1, e2, e3, e4 = st.columns(4)
    with e1:
        if pdf_error:
            st.error(f"PDF generation failed: {pdf_error}")
        else:
            st.download_button(
                "Download PDF report",
                data=pdf_bytes,
                file_name=f"{basename}.pdf",
                mime="application/pdf",
                width="stretch",
                key="dl_pdf",
                help="Survey details, calculations, calibration record, charts, statistics, quality flags, events, station marks and SIMULATED banner (if applicable).",
            )
            st.caption(f"{len(pdf_bytes) / 1024:.0f} KB · A4 · includes charts")
    with e2:
        st.download_button(
            "Download raw telemetry CSV",
            data=raw_bytes,
            file_name=f"{slug}{data_tag}_raw.csv",
            mime="text/csv",
            width="stretch",
            key="dl_raw",
            help="Exact packets stored in raw_sensor_readings including raw_json; never modified by calibration.",
        )
        st.caption(f"{len(raw_df)} rows · raw_sensor_readings")
    with e3:
        st.download_button(
            "Download processed data CSV",
            data=proc_bytes,
            file_name=f"{slug}{data_tag}_processed.csv",
            mime="text/csv",
            width="stretch",
            key="dl_processed",
            help="Calibrated, tilt-corrected readings with quality flags, calibration id and manual station assignments.",
        )
        st.caption(f"{len(proc_df)} rows · processed_readings")
    with e4:
        st.download_button(
            "Download system events CSV",
            data=events_bytes,
            file_name=f"{slug}{data_tag}_events.csv",
            mime="text/csv",
            width="stretch",
            key="dl_events",
            help="Audit trail: survey creation, status changes, ingested faults, rejections, calibration changes and station marks.",
        )
        st.caption(f"{len(db.list_events(limit=1000, survey_id=sid))} events for this survey")

    # ------------------------------------------------------------- previews
    common.section("Report preview", "Key content included in the PDF report. The downloadable PDF is the authoritative formatted document.")
    left, right = st.columns(2)
    with left:
        st.markdown("**1. Survey details**")
        detail_rows = [
            ("Survey ID", sid),
            ("Status", str(survey.get("status", "")).upper()),
            ("Data classification", "SIMULATED - synthetic, not a field measurement" if survey.get("is_simulated") else "Field-recorded telemetry"),
            ("Location", survey.get("location") or "-"),
            ("Operator", survey.get("operator_id") or "-"),
            ("Span / stations", f"{float(survey['span_length_m']):.2f} m · {float(survey['start_station_m']):.1f} to {float(survey['end_station_m']):.1f} m"),
            ("Target sampling interval", f"{float(survey['target_sampling_interval_s']):.3f} s"),
            ("Reference sensor height", f"{float(survey['reference_sensor_height_m']):.3f} m (operator-entered)" if survey.get("reference_sensor_height_m") is not None else "Not recorded"),
            ("Reference temperature", f"{float(survey['reference_temperature_c']):.1f} degC (assumed)"),
            ("Sensor mounting", f"TOF400F: {survey.get('tof_mounting')} · HC-SR04: {survey.get('ultrasonic_mounting')} · MPU6050: chassis"),
            ("Created / started / ended", f"{survey.get('created_at')} / {survey.get('started_at') or '-'} / {survey.get('ended_at') or '-'}"),
            ("Notes", survey.get("notes") or "-"),
        ]
        common.df_table(pd.DataFrame(detail_rows, columns=["Field", "Value"]))
    with right:
        st.markdown("**2. Calibration used for processed readings**")
        cal_rows = [
            ("Calibration record", f"#{calib.id} · {calib.name}"),
            ("TOF400F scale / offset", f"{calib.tof_scale:.6f} / {calib.tof_offset_m:+.6f} m"),
            ("HC-SR04 offset", f"{calib.ultrasonic_offset_m * 1000:+.2f} mm"),
            ("Reference temperature", f"{calib.reference_temperature_c:.1f} degC"),
            ("Complementary alpha", f"{calib.complementary_alpha:.3f}"),
            ("Mounting offsets", f"pitch {calib.mounting_pitch_offset_deg:+.2f} deg / roll {calib.mounting_roll_offset_deg:+.2f} deg"),
            ("Accel bias (g)", f"X {calib.accel_bias_x_g:+.4f} / Y {calib.accel_bias_y_g:+.4f} / Z {calib.accel_bias_z_g:+.4f}"),
            ("Gyro bias (deg/s)", f"X {calib.gyro_bias_x_dps:+.3f} / Y {calib.gyro_bias_y_dps:+.3f} / Z {calib.gyro_bias_z_dps:+.3f}"),
            ("Station marks", f"{len(marks)} manual operator marks"),
            ("Telemetry time span", f"{common.fmt(proc_df['time_s'].min() if len(proc_df) else None, 2, ' s')} to {common.fmt(proc_df['time_s'].max() if len(proc_df) else None, 2, ' s')}"),
        ]
        common.df_table(pd.DataFrame(cal_rows, columns=["Parameter", "Value"]))

    if len(proc_df) > 0:
        st.markdown("**3. Chart previews**")
        if has_station_data(proc_df):
            x_col, x_title = "station_m", "Survey station (m, manual marks)"
        else:
            x_col, x_title = "time_s", "Elapsed survey time (s)"
        g1, g2 = st.columns(2)
        with g1:
            common.show_plot(charts.distance_chart(proc_df, x_col, x_title), key="rep_dist")
            common.show_plot(charts.orientation_chart(proc_df, x_col, x_title), key="rep_orient")
        with g2:
            common.show_plot(charts.vertical_clearance_chart(proc_df, x_col, x_title), key="rep_clear")
            common.show_plot(charts.disagreement_chart(proc_df, x_col, x_title), key="rep_diff")

    st.markdown("**4. Recent system events**")
    if events:
        event_df = pd.DataFrame(
            [{"Time (UTC)": e["timestamp"], "Severity": e["severity"].upper(), "Event": e["event_type"], "Message": str(e["message"])[:140]} for e in events[:15]]
        )
        common.df_table(event_df)
    else:
        st.caption("No events recorded for this survey.")

    with st.expander("What the PDF report contains"):
        st.markdown(
            "1. **Survey details** and a prominent SIMULATED banner when applicable (also printed in the footer of every page).\n"
            "2. **Executive summary**: packet counts, validity, quality score and scope statement.\n"
            "3. **Calculations, equations, assumptions and limitations** (TOF calibration, ultrasonic sound speed and assumed temperature, MPU tilt fusion, tilt correction, sensor comparison, ground elevation conditions, positioning limits).\n"
            "4. **Calibration record** used for the processed readings.\n"
            "5. **Charts** (native vector drawings): ground distance, vertical clearance, pitch/roll, sensor disagreement.\n"
            "6. **Statistical summary** (n, mean, std, min, max, median, P95, CV%).\n"
            "7. **Data-quality summary and flag counts**, explicitly stating that raw values are preserved and invalid/missing values are not replaced.\n"
            "8. **Recent system events** (audit trail).\n"
            "9. **Manual station marks** table and the positioning-limitations disclaimer."
        )
    common.limitations_expander()
