"""PDF and CSV report generation for ACSSLS surveys."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import numpy as np
import pandas as pd
from reportlab.graphics.shapes import Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import config
from .analytics import (
    describe_series,
    flag_counts,
    has_station_data,
    quality_summary,
    vibration_metrics,
)
from .calculations import Calibration
from .database import Database
from .processing import parse_flags

REPORT_COLORS = {
    "tof": colors.HexColor("#0284c7"),
    "ultrasonic": colors.HexColor("#d97706"),
    "pitch": colors.HexColor("#059669"),
    "roll": colors.HexColor("#db2777"),
    "diff": colors.HexColor("#dc2626"),
    "grid": colors.HexColor("#dbe3ee"),
    "axis": colors.HexColor("#64748b"),
    "text": colors.HexColor("#334155"),
    "navy": colors.HexColor("#0f3b66"),
    "sim_bg": colors.HexColor("#fef3c7"),
    "sim_border": colors.HexColor("#d97706"),
    "label_bg": colors.HexColor("#eef2f7"),
}


def safe_slug(text: Any) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", str(text)).strip("_")
    return slug or "survey"


def report_basename(survey: dict[str, Any]) -> str:
    tag = "_SIMULATED" if survey.get("is_simulated") else ""
    return f"{safe_slug(survey.get('survey_id', 'survey'))}{tag}_report"


def summarize_survey(db: Database, survey_id: str) -> dict[str, Any]:
    survey = db.get_survey(survey_id)
    if survey is None:
        raise ValueError(f"Survey '{survey_id}' does not exist.")
    raw_df = db.fetch_raw_df(survey_id)
    proc_df = db.fetch_processed_df(survey_id)
    calib = db.get_calibration(survey.get("calibration_id")) or db.get_active_calibration()
    return {
        "survey": survey,
        "raw_df": raw_df,
        "proc_df": proc_df,
        "calibration": calib,
        "marks": db.list_station_marks(survey_id),
        "events": db.list_events(limit=25, survey_id=survey_id),
        "quality": quality_summary(raw_df, proc_df),
        "vibration": vibration_metrics(proc_df),
    }


# --------------------------------------------------------------------- CSV
def raw_csv_bytes(db: Database, survey_id: str) -> bytes:
    df = db.fetch_raw_df(survey_id)
    return df.to_csv(index=False).encode("utf-8-sig")


def processed_csv_bytes(db: Database, survey_id: str) -> bytes:
    df = db.fetch_processed_df(survey_id)
    if len(df):
        df = df.copy()
        df["flags_readable"] = df["quality_flags"].map(
            lambda raw: "; ".join(config.FLAG_LABELS.get(f, f) for f in parse_flags(raw))
        )
    return df.to_csv(index=False).encode("utf-8-sig")


def events_csv_bytes(db: Database, survey_id: str) -> bytes:
    events = db.list_events(limit=1000, survey_id=survey_id)
    df = pd.DataFrame(events) if events else pd.DataFrame(columns=["id", "timestamp", "event_type", "severity", "source", "survey_id", "message", "details"])
    return df.to_csv(index=False).encode("utf-8-sig")


# ------------------------------------------------------------- PDF helpers
def _fmt_tick(value: float) -> str:
    a = abs(value)
    if a >= 100:
        return f"{value:.0f}"
    if a >= 10:
        return f"{value:.1f}"
    if a >= 1:
        return f"{value:.2f}"
    return f"{value:.3f}"


def _chart_drawing(
    series: list[dict[str, Any]],
    *,
    x_label: str,
    y_label: str,
    width: float = 172 * mm,
    height: float = 62 * mm,
) -> Drawing:
    """Draw a compact multi-series line chart using native ReportLab shapes."""
    w, h = float(width), float(height)
    d = Drawing(w, h)
    left, right, top, bottom = 38.0, 10.0, 18.0, 26.0
    plot_w = max(w - left - right, 10.0)
    plot_h = max(h - top - bottom, 10.0)
    clean: list[tuple[dict[str, Any], np.ndarray, np.ndarray, np.ndarray]] = []
    all_x: list[float] = []
    all_y: list[float] = []
    for s in series:
        xs = np.asarray(s.get("x", []), dtype=float)
        ys = np.asarray(s.get("y", []), dtype=float)
        n = min(len(xs), len(ys))
        xs, ys = xs[:n], ys[:n]
        ok = np.isfinite(xs) & np.isfinite(ys)
        clean.append((s, xs, ys, ok))
        if ok.any():
            all_x.extend(xs[ok].tolist())
            all_y.extend(ys[ok].tolist())

    d.add(Rect(0, 0, w, h, fillColor=colors.HexColor("#f8fafc"), strokeColor=None))
    if not all_x:
        d.add(String(w / 2.0, h / 2.0, "No valid data available for this chart", textAnchor="middle", fontSize=8, fillColor=REPORT_COLORS["axis"]))
        return d

    xmin, xmax = min(all_x), max(all_x)
    ymin, ymax = min(all_y), max(all_y)
    if abs(xmax - xmin) < 1e-12:
        xmin -= 1.0
        xmax += 1.0
    if abs(ymax - ymin) < 1e-12:
        pad = max(abs(ymax) * 0.05, 0.01)
        ymin -= pad
        ymax += pad
    else:
        pad = (ymax - ymin) * 0.10
        ymin -= pad
        ymax += pad

    def sx(v: float) -> float:
        return left + (v - xmin) / (xmax - xmin) * plot_w

    def sy(v: float) -> float:
        return bottom + (v - ymin) / (ymax - ymin) * plot_h

    for i in range(5):
        yv = ymin + (ymax - ymin) * i / 4.0
        yy = sy(yv)
        d.add(Line(left, yy, left + plot_w, yy, strokeColor=REPORT_COLORS["grid"], strokeWidth=0.5))
        d.add(String(left - 4, yy - 2.5, _fmt_tick(yv), textAnchor="end", fontSize=6.5, fillColor=REPORT_COLORS["text"]))
        xv = xmin + (xmax - xmin) * i / 4.0
        xx = sx(xv)
        d.add(Line(xx, bottom, xx, bottom + plot_h, strokeColor=REPORT_COLORS["grid"], strokeWidth=0.35))
        d.add(String(xx, bottom - 9, _fmt_tick(xv), textAnchor="middle", fontSize=6.5, fillColor=REPORT_COLORS["text"]))

    d.add(Line(left, bottom, left + plot_w, bottom, strokeColor=REPORT_COLORS["axis"], strokeWidth=0.8))
    d.add(Line(left, bottom, left, bottom + plot_h, strokeColor=REPORT_COLORS["axis"], strokeWidth=0.8))
    d.add(String(left + plot_w / 2.0, 4, x_label, textAnchor="middle", fontSize=7, fillColor=REPORT_COLORS["text"]))
    d.add(String(left, h - 10, y_label, textAnchor="start", fontSize=7, fillColor=REPORT_COLORS["text"]))

    # Legend along the top (right-aligned)
    lx = left + plot_w
    for s in reversed(series):
        label = str(s.get("label", ""))
        tw = 3.5 * len(label) + 18
        lx -= tw
        d.add(Line(lx, h - 8, lx + 10, h - 8, strokeColor=s["color"], strokeWidth=1.6))
        d.add(String(lx + 12, h - 10.5, label, fontSize=6.5, fillColor=REPORT_COLORS["text"]))

    for s, xs, ys, ok in clean:
        segment: list[tuple[float, float]] = []
        for xv, yv, good in zip(xs, ys, ok):
            if good:
                segment.append((sx(float(xv)), sy(float(yv))))
            else:
                if len(segment) > 1:
                    d.add(PolyLine(segment, strokeColor=s["color"], strokeWidth=1.15))
                elif len(segment) == 1:
                    px, py = segment[0]
                    d.add(Rect(px - 0.8, py - 0.8, 1.6, 1.6, fillColor=s["color"], strokeColor=None))
                segment = []
        if len(segment) > 1:
            d.add(PolyLine(segment, strokeColor=s["color"], strokeWidth=1.15))
        elif len(segment) == 1:
            px, py = segment[0]
            d.add(Rect(px - 0.8, py - 0.8, 1.6, 1.6, fillColor=s["color"], strokeColor=None))
    return d


def _kv_table(rows: list[tuple[str, str]], *, label_w: float = 46 * mm, value_w: float = 118 * mm) -> Table:
    data = [[Paragraph(f"<b>{xml_escape(str(k))}</b>", _get_styles()["cell"]), Paragraph(xml_escape(str(v)), _get_styles()["cell"])] for k, v in rows]
    table = Table(data, colWidths=[label_w, value_w], repeatRows=0)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), REPORT_COLORS["label_bg"]),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            ]
        )
    )
    return table


def _grid_table(header: list[str], rows: list[list[str]], col_widths: list[float]) -> Table:
    st = _get_styles()["cell_small"]
    data = [[Paragraph(f"<b>{xml_escape(str(h))}</b>", st) for h in header]]
    data += [[Paragraph(xml_escape(str(c)), st) for c in row] for row in rows]
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dbe7f5")),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3.5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return table


_STYLES_CACHE: dict[str, ParagraphStyle] | None = None


def _get_styles() -> dict[str, ParagraphStyle]:
    global _STYLES_CACHE
    if _STYLES_CACHE is not None:
        return _STYLES_CACHE
    base = getSampleStyleSheet()
    _STYLES_CACHE = {
        "title": ParagraphStyle("AcsslsTitle", parent=base["Title"], fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=colors.HexColor("#0f172a"), alignment=0, spaceAfter=2),
        "subtitle": ParagraphStyle("AcsslsSubtitle", parent=base["Normal"], fontName="Helvetica", fontSize=9, leading=12, textColor=colors.HexColor("#475569"), spaceAfter=8),
        "h2": ParagraphStyle("AcsslsH2", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=11.5, leading=15, textColor=REPORT_COLORS["navy"], spaceBefore=9, spaceAfter=4),
        "body": ParagraphStyle("AcsslsBody", parent=base["Normal"], fontName="Helvetica", fontSize=8.6, leading=11.8, textColor=colors.HexColor("#1f2937"), spaceAfter=4),
        "small": ParagraphStyle("AcsslsSmall", parent=base["Normal"], fontName="Helvetica", fontSize=7.4, leading=10, textColor=colors.HexColor("#475569"), spaceAfter=3),
        "cell": ParagraphStyle("AcsslsCell", parent=base["Normal"], fontName="Helvetica", fontSize=7.9, leading=10.2, textColor=colors.HexColor("#1f2937")),
        "cell_small": ParagraphStyle("AcsslsCellSmall", parent=base["Normal"], fontName="Helvetica", fontSize=7.1, leading=9.2, textColor=colors.HexColor("#1f2937")),
        "banner": ParagraphStyle("AcsslsBanner", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=8.8, leading=11.5, textColor=colors.HexColor("#92400e")),
    }
    return _STYLES_CACHE


def _station_or_time(proc_df: pd.DataFrame) -> tuple[str, str, str]:
    if has_station_data(proc_df):
        return "station_m", "Survey station (m, manual operator marks)", "station"
    return "time_s", "Elapsed survey time (s)", "time"


def build_pdf_report(db: Database, survey_id: str) -> bytes:
    """Generate the complete survey PDF report as bytes."""
    bundle = summarize_survey(db, survey_id)
    survey = bundle["survey"]
    raw_df: pd.DataFrame = bundle["raw_df"]
    proc_df: pd.DataFrame = bundle["proc_df"]
    calib: Calibration = bundle["calibration"]
    quality: dict[str, Any] = bundle["quality"]
    vib: dict[str, Any] = bundle["vibration"]
    marks: list[dict[str, Any]] = bundle["marks"]
    events: list[dict[str, Any]] = bundle["events"]
    styles = _get_styles()
    buffer = BytesIO()
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    is_sim = bool(survey.get("is_simulated"))
    survey_label = str(survey["survey_id"])

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=17 * mm,
        rightMargin=17 * mm,
        topMargin=16 * mm,
        bottomMargin=17 * mm,
        title=f"ACSSLS Survey Report - {survey_label}",
        author="ACSSLS Phase 1",
        subject="Ground-clearance survey report" + (" (SIMULATED)" if is_sim else ""),
    )

    def _footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.setStrokeColor(colors.HexColor("#cbd5e1"))
        canvas.setLineWidth(0.4)
        canvas.line(17 * mm, 12 * mm, A4[0] - 17 * mm, 12 * mm)
        left_text = f"ACSSLS Phase 1  |  Survey {survey_label}" + ("  |  SIMULATED DATA" if is_sim else "")
        canvas.drawString(17 * mm, 8 * mm, left_text)
        canvas.drawRightString(A4[0] - 17 * mm, 8 * mm, f"Page {doc_obj.page}")
        canvas.restoreState()

    story: list[Any] = []
    story.append(Paragraph("ACSSLS Survey Report", styles["title"]))
    story.append(
        Paragraph(
            "Automated Cable Sag and Span-Level Surveying System - Phase 1 | Ground clearance, rover orientation and sensor agreement",
            styles["subtitle"],
        )
    )
    if is_sim:
        banner = Paragraph(
            "SIMULATED DATA - This survey was generated synthetically by the built-in simulator for software "
            "development and demonstration. It does NOT represent real field measurements and must not be used "
            "for engineering decisions.",
            styles["banner"],
        )
        t = Table([[banner]], colWidths=[164 * mm])
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), REPORT_COLORS["sim_bg"]),
                    ("BOX", (0, 0), (-1, -1), 1.0, REPORT_COLORS["sim_border"]),
                    ("LEFTPADDING", (0, 0), (-1, -1), 7),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(t)
        story.append(Spacer(1, 5))

    # 1. Survey details
    story.append(Paragraph("1. Survey details", styles["h2"]))
    marks_count = len(marks)
    detail_rows = [
        ("Survey ID", survey_label),
        ("Data classification", "SIMULATED (synthetic) - not real field data" if is_sim else "Field survey telemetry"),
        ("Survey status", str(survey["status"]).upper()),
        ("Location", survey["location"] or "-"),
        ("Operator ID", survey["operator_id"] or "-"),
        ("Created / started / ended", f"{survey['created_at']} / {survey['started_at'] or '-'} / {survey['ended_at'] or '-'}"),
        ("Nominal span length", f"{float(survey['span_length_m']):.2f} m"),
        ("Station range", f"{float(survey['start_station_m']):.2f} m to {float(survey['end_station_m']):.2f} m"),
        ("Target sampling interval", f"{float(survey['target_sampling_interval_s']):.3f} s"),
        ("Reference sensor height", f"{float(survey['reference_sensor_height_m']):.3f} m" if survey["reference_sensor_height_m"] is not None else "Not recorded (relative profile only)"),
        ("Sensor mounting", f"TOF400F: {survey['tof_mounting']}; HC-SR04: {survey['ultrasonic_mounting']}; MPU6050: rover chassis"),
        ("Reference temperature assumption", f"{float(survey['reference_temperature_c']):.1f} degC (no temperature sensor available)"),
        ("Manual station marks", f"{marks_count} mark(s) recorded by operator" if marks_count else "None (time-based analysis only)"),
        ("Notes", survey["notes"] or "-"),
    ]
    story.append(_kv_table(detail_rows))

    # 2. Executive summary
    story.append(Paragraph("2. Executive summary", styles["h2"]))
    tof_stats = describe_series(proc_df.get("tof_corrected_m") if len(proc_df) else None)
    u_stats = describe_series(proc_df.get("ultrasonic_corrected_m") if len(proc_df) else None)
    clear_stats = describe_series(proc_df.get("tilt_tof_m") if len(proc_df) else None)
    diff_stats = describe_series(proc_df.get("sensor_abs_diff_m") if len(proc_df) else None)
    pitch_stats = describe_series(proc_df.get("pitch_deg") if len(proc_df) else None)
    roll_stats = describe_series(proc_df.get("roll_deg") if len(proc_df) else None)

    def _m(stats: dict[str, Any], key: str, digits: int = 3, factor: float = 1.0, unit: str = "") -> str:
        v = stats.get(key)
        return "-" if v is None else f"{v * factor:.{digits}f}{unit}"

    summary_rows = [
        ("Packets received / expected", f"{quality['packets_received']} / {quality['packets_expected']}"),
        ("Missing packets", str(quality["missing_packets"]) + (f" (sequences: {', '.join(str(s) for s in quality['missing_sequences'])})" if quality["missing_sequences"] else "")),
        ("Valid packets (all three sensors)", f"{quality['valid_packets']} ({quality['valid_pct']:.1f}%)"),
        ("Outliers flagged", str(quality["outliers"])),
        ("TOF vs ultrasonic warnings", str(quality["disagreement_warnings"])),
        ("Data-quality score (heuristic)", f"{quality['quality_score']:.1f} / 100"),
        ("TOF400F corrected distance (mean)", _m(tof_stats, "mean", 3, 1.0, " m")),
        ("HC-SR04 corrected distance (mean)", _m(u_stats, "mean", 3, 1.0, " m")),
        ("Mean absolute sensor disagreement", _m(diff_stats, "mean", 2, 1000.0, " mm")),
        ("Vertical ground clearance (mean)", _m(clear_stats, "mean", 3, 1.0, " m")),
        ("Vertical ground clearance (min / max)", f"{_m(clear_stats, 'min', 3, 1.0, ' m')} / {_m(clear_stats, 'max', 3, 1.0, ' m')}"),
        ("Clearance variation range (max - min)", _m(clear_stats, "range", 1, 1000.0, " mm")),
        ("Pitch mean (min / max)", f"{_m(pitch_stats, 'mean', 2)} deg ({_m(pitch_stats, 'min', 2)} / {_m(pitch_stats, 'max', 2)} deg)"),
        ("Roll mean (min / max)", f"{_m(roll_stats, 'mean', 2)} deg ({_m(roll_stats, 'min', 2)} / {_m(roll_stats, 'max', 2)} deg)"),
        ("Vibration indicator (RMS / peak)", f"{'-' if vib.get('vib_rms_g') is None else format(vib['vib_rms_g'], '.4f')} g / {'-' if vib.get('vib_peak_g') is None else format(vib['vib_peak_g'], '.4f')} g"),
    ]
    story.append(_kv_table(summary_rows))

    # 3. Scope, equations and assumptions
    story.append(Paragraph("3. Calculations, scope and assumptions", styles["h2"]))
    eq_lines = [
        "<b>TOF400F:</b> D_TOF,c = (D_mm / 1000) * a_T + b_T. Scale a_T and offset b_T come from the calibration record.",
        "<b>HC-SR04:</b> D_U = t * v_s / 2 with v_s = 331.3 + 0.606 * T. Temperature T is a configurable assumption because no temperature sensor is installed.",
        "<b>MPU6050 tilt:</b> pitch_acc = atan2(-a_x, sqrt(a_y^2 + a_z^2)); roll_acc = atan2(a_y, a_z); biases are subtracted before use. Fused angle: theta_t = alpha * (theta_{t-1} + omega * dt) + (1 - alpha) * theta_acc (alpha = %.2f)." % calib.complementary_alpha,
        "<b>Tilt correction:</b> D_vertical = D_c * cos(pitch) * cos(roll), using body angles plus mounting alignment offsets.",
        "<b>Sensor comparison:</b> E = D_U,c - D_TOF,c; percentage disagreement is relative to TOF with zero-denominator protection.",
        "<b>Ground elevation:</b> Z_ground = Z_sensor - D_vertical. Absolute elevation is only meaningful if Z_sensor is independently known; otherwise the output is a relative ground-clearance profile.",
    ]
    for line in eq_lines:
        story.append(Paragraph(line, styles["body"]))
    story.append(Paragraph("<b>Limitations:</b> " + xml_escape(config.DISCLAIMER), styles["small"]))

    # 4. Calibration record
    story.append(Paragraph("4. Calibration record used", styles["h2"]))
    cal_rows = [
        ("Calibration name / ID", f"{calib.name} (id {calib.id if calib.id is not None else '-'})"),
        ("Created at", calib.created_at or "-"),
        ("TOF scale a_T / offset b_T", f"{calib.tof_scale:.4f} / {calib.tof_offset_m:.4f} m"),
        ("Ultrasonic offset b_U", f"{calib.ultrasonic_offset_m:.4f} m"),
        ("MPU6050 accel bias (X, Y, Z)", f"{calib.accel_bias_x_g:.4f}, {calib.accel_bias_y_g:.4f}, {calib.accel_bias_z_g:.4f} g"),
        ("MPU6050 gyro bias (X, Y, Z)", f"{calib.gyro_bias_x_dps:.4f}, {calib.gyro_bias_y_dps:.4f}, {calib.gyro_bias_z_dps:.4f} deg/s"),
        ("Mounting alignment offsets (pitch, roll)", f"{calib.mounting_pitch_offset_deg:.3f} deg, {calib.mounting_roll_offset_deg:.3f} deg"),
        ("Sensor mounting separation", f"{calib.sensor_separation_m:.4f} m"),
        ("Reference temperature / alpha", f"{calib.reference_temperature_c:.1f} degC / {calib.complementary_alpha:.2f}"),
        ("Mounting orientations", f"TOF: {calib.tof_mounting}; Ultrasonic: {calib.ultrasonic_mounting}"),
        ("Notes", calib.notes or "-"),
    ]
    story.append(_kv_table(cal_rows))

    # 5. Charts
    story.append(Paragraph("5. Charts", styles["h2"]))
    x_col, x_label, _ = _station_or_time(proc_df)
    has_data = len(proc_df) > 0
    story.append(Paragraph("<b>5.1 Corrected ground distance - TOF400F vs HC-SR04</b>", styles["body"]))
    story.append(
        _chart_drawing(
            [
                {"label": "TOF400F corrected (m)", "x": proc_df[x_col] if has_data else [], "y": proc_df["tof_corrected_m"] if has_data else [], "color": REPORT_COLORS["tof"]},
                {"label": "HC-SR04 corrected (m)", "x": proc_df[x_col] if has_data else [], "y": proc_df["ultrasonic_corrected_m"] if has_data else [], "color": REPORT_COLORS["ultrasonic"]},
            ],
            x_label=x_label,
            y_label="Ground distance (m)",
        )
    )
    story.append(Spacer(1, 4))
    story.append(Paragraph("<b>5.2 Tilt-corrected vertical ground-clearance profile</b>", styles["body"]))
    story.append(
        _chart_drawing(
            [
                {"label": "TOF vertical range (m)", "x": proc_df[x_col] if has_data else [], "y": proc_df["tilt_tof_m"] if has_data else [], "color": REPORT_COLORS["tof"]},
                {"label": "HC-SR04 vertical range (m)", "x": proc_df[x_col] if has_data else [], "y": proc_df["tilt_ultrasonic_m"] if has_data else [], "color": REPORT_COLORS["ultrasonic"]},
            ],
            x_label=x_label,
            y_label="Vertical clearance (m)",
        )
    )
    story.append(Spacer(1, 4))
    story.append(Paragraph("<b>5.3 Rover pitch and roll (complementary-filtered)</b>", styles["body"]))
    story.append(
        _chart_drawing(
            [
                {"label": "Pitch (deg)", "x": proc_df[x_col] if has_data else [], "y": proc_df["pitch_deg"] if has_data else [], "color": REPORT_COLORS["pitch"]},
                {"label": "Roll (deg)", "x": proc_df[x_col] if has_data else [], "y": proc_df["roll_deg"] if has_data else [], "color": REPORT_COLORS["roll"]},
            ],
            x_label=x_label,
            y_label="Angle (deg)",
        )
    )
    story.append(Spacer(1, 4))
    story.append(Paragraph("<b>5.4 Absolute sensor disagreement |D_U - D_TOF|</b>", styles["body"]))
    abs_diff_mm = proc_df["sensor_abs_diff_m"] * 1000.0 if has_data else []
    story.append(
        _chart_drawing(
            [
                {"label": "|Ultrasonic - TOF| (mm)", "x": proc_df[x_col] if has_data else [], "y": abs_diff_mm, "color": REPORT_COLORS["diff"]},
            ],
            x_label=x_label,
            y_label="Absolute difference (mm)",
            height=54 * mm,
        )
    )

    # 6. Statistical summary
    story.append(Paragraph("6. Statistical summary", styles["h2"]))
    stat_specs = [
        ("TOF400F corrected distance (m)", "tof_corrected_m", 1.0, 3),
        ("HC-SR04 corrected distance (m)", "ultrasonic_corrected_m", 1.0, 3),
        ("Tilt-corrected TOF vertical range (m)", "tilt_tof_m", 1.0, 3),
        ("Tilt-corrected ultrasonic vertical range (m)", "tilt_ultrasonic_m", 1.0, 3),
        ("Absolute sensor disagreement (mm)", "sensor_abs_diff_m", 1000.0, 2),
        ("Pitch (deg)", "pitch_deg", 1.0, 2),
        ("Roll (deg)", "roll_deg", 1.0, 2),
    ]

    def _cell_val(stats: dict[str, Any], key: str, factor: float, digits: int) -> str:
        v = stats.get(key)
        return "-" if v is None else f"{v * factor:.{digits}f}"

    stat_rows = []
    for label, col, factor, digits in stat_specs:
        st = describe_series(proc_df[col] if has_data and col in proc_df.columns else None)
        stat_rows.append(
            [
                label,
                str(st["count"]),
                _cell_val(st, "mean", factor, digits),
                _cell_val(st, "std", factor, digits),
                _cell_val(st, "min", factor, digits),
                _cell_val(st, "max", factor, digits),
                _cell_val(st, "median", factor, digits),
                _cell_val(st, "p95", factor, digits),
                _cell_val(st, "cv_pct", 1.0, 1),
            ]
        )
    story.append(
        _grid_table(
            ["Quantity", "n", "Mean", "Std", "Min", "Max", "Median", "P95", "CV %"],
            stat_rows,
            [42 * mm, 9 * mm, 15 * mm, 14 * mm, 14 * mm, 14 * mm, 15 * mm, 14 * mm, 12 * mm],
        )
    )

    # 7. Data quality
    story.append(Paragraph("7. Data quality summary", styles["h2"]))
    q_rows = [
        ["Valid packets (all sensors)", str(quality["valid_packets"]), f"{quality['valid_pct']:.1f}% of received"],
        ["TOF400F valid readings", str(quality["tof_valid"]), f"of {quality['packets_received']} received"],
        ["HC-SR04 valid readings", str(quality["ultrasonic_valid"]), f"of {quality['packets_received']} received"],
        ["MPU6050 valid readings", str(quality["mpu_valid"]), f"of {quality['packets_received']} received"],
        ["Missing packets", str(quality["missing_packets"]), ", ".join(str(s) for s in quality["missing_sequences"]) or "none"],
        ["Outliers flagged", str(quality["outliers"]), "Rolling Hampel/MAD test; original values preserved"],
        ["Heuristic quality score", f"{quality['quality_score']:.1f} / 100", "60% validity + 25% outlier-free + 15% completeness"],
    ]
    story.append(_grid_table(["Metric", "Value", "Detail"], q_rows, [52 * mm, 22 * mm, 90 * mm]))
    flags = flag_counts(proc_df)
    if flags:
        story.append(Spacer(1, 4))
        flag_rows = [[config.FLAG_LABELS.get(k, k), str(v)] for k, v in sorted(flags.items(), key=lambda kv: (-kv[1], kv[0]))]
        story.append(_grid_table(["Quality flag", "Count"], flag_rows, [120 * mm, 20 * mm]))

    # 8. Events
    if events:
        story.append(Paragraph("8. Recent system events", styles["h2"]))
        ev_rows = []
        for ev in events[:20]:
            msg = str(ev.get("message") or "")
            if len(msg) > 120:
                msg = msg[:117] + "..."
            ev_rows.append([str(ev.get("timestamp") or ""), str(ev.get("severity") or ""), str(ev.get("event_type") or ""), msg])
        story.append(_grid_table(["Timestamp (UTC)", "Sev.", "Event", "Message"], ev_rows, [30 * mm, 12 * mm, 32 * mm, 90 * mm]))

    # 9. Manual station marks
    if marks:
        story.append(Paragraph("9. Manual station marks (independently measured)", styles["h2"]))
        mark_rows = [
            [str(m["sequence_no"]), f"{float(m['station_m']):.3f}", "SIMULATED" if m.get("is_simulated") else "operator", str(m.get("note") or "")]
            for m in marks
        ]
        story.append(_grid_table(["Sequence", "Station (m)", "Source", "Note"], mark_rows, [20 * mm, 24 * mm, 24 * mm, 96 * mm]))

    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "Report generated by ACSSLS Phase 1 on "
            + xml_escape(generated_at)
            + ". Sensors: TOF400F (downward), HC-SR04 (downward), MPU6050 (chassis). "
            + ("SIMULATED DATA - not real field measurements. " if is_sim else "")
            + xml_escape(config.DISCLAIMER),
            styles["small"],
        )
    )

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()
