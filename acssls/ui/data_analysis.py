"""Page 7 - Data Analysis (quality, display filtering, statistics, repeatability)."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from .. import charts, config
from ..analytics import describe_series, flag_counts, flagged_rows, missing_sequences, quality_summary, smoothing, x_axis_spec
from ..database import Database
from ..processing import parse_flags
from . import common

_METRICS: dict[str, tuple[str, str, str]] = {
    "TOF400F vertical ground clearance (m)": ("tilt_tof_m", "Vertical ground clearance (m)", "m"),
    "HC-SR04 vertical ground clearance (m)": ("tilt_ultrasonic_m", "Vertical ground clearance (m)", "m"),
    "TOF400F calibrated distance (m)": ("tof_corrected_m", "Calibrated distance (m)", "m"),
    "HC-SR04 calibrated distance (m)": ("ultrasonic_corrected_m", "Calibrated distance (m)", "m"),
    "Pitch (deg)": ("pitch_deg", "Pitch (deg)", "deg"),
    "Roll (deg)": ("roll_deg", "Roll (deg)", "deg"),
    "Accel magnitude (g)": ("accel_magnitude_g", "Acceleration magnitude (g)", "g"),
    "Sensor disagreement |E| (m)": ("sensor_abs_diff_m", "Absolute sensor difference (m)", "m"),
}


def _stats_row(label: str, values: pd.Series, scale: float = 1.0, digits: int = 4) -> dict[str, Any]:
    d = describe_series(pd.to_numeric(values, errors="coerce") * scale)
    return {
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


def _flag_summary_df(proc_df: pd.DataFrame) -> pd.DataFrame:
    counts = flag_counts(proc_df)
    if not counts:
        return pd.DataFrame()
    rows = []
    for flag, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        rows.append(
            {
                "Flag": config.FLAG_LABELS.get(flag, flag),
                "Code": flag,
                "Packets": n,
                "Class": "Warning" if flag in config.WARNING_FLAGS else "Invalidating",
            }
        )
    return pd.DataFrame(rows)


def _repeatability_section(db: Database) -> None:
    common.section(
        "Survey repeatability comparison",
        "Compare tilt-corrected ground-clearance profiles across repeated surveys. Profiles are aligned by measured station where available, otherwise by normalised elapsed time.",
    )
    surveys = [s for s in db.list_surveys() if s.get("processed_count", 0) > 0]
    if len(surveys) < 2:
        st.caption("At least two surveys with processed readings are required for a repeatability comparison. Generate the sample dataset in Survey Management to try this feature.")
        return
    options = [s["survey_id"] for s in surveys]
    status_by_id = {s["survey_id"]: s for s in surveys}
    default = [sid for sid in options if status_by_id[sid].get("is_simulated")][:2]
    if len(default) < 2:
        default = options[:2]
    stored = st.session_state.get("repeat_surveys")
    ms_kwargs: dict[str, Any] = {}
    if stored is None:
        ms_kwargs["default"] = default
    elif stored and not any(sid in options for sid in stored):
        st.session_state["repeat_surveys"] = default
    elif any(sid not in options for sid in stored):
        st.session_state["repeat_surveys"] = [sid for sid in stored if sid in options]

    r1, r2 = st.columns([2.6, 1.2])
    with r1:
        selected = st.multiselect(
            "Surveys to compare",
            options=options,
            format_func=lambda sid: f"{sid} · {status_by_id[sid]['status']} · {'SIMULATED' if status_by_id[sid].get('is_simulated') else 'field'} · {status_by_id[sid].get('processed_count', 0)} readings",
            key="repeat_surveys",
            **ms_kwargs,
        )
    with r2:
        axis_choice = st.selectbox("Alignment axis", ["Measured station (m)", "Normalised progress (%)"], index=0, key="repeat_axis")

    if len(selected) < 2:
        st.caption("Select at least two surveys.")
        return

    frames: dict[str, pd.DataFrame] = {}
    for sid in selected:
        frames[sid] = db.fetch_processed_df(sid)

    use_station = axis_choice.startswith("Measured")
    if use_station and not all(pd.to_numeric(frames[sid].get("station_m"), errors="coerce").notna().any() for sid in selected):
        st.warning("One or more selected surveys have no manual station marks. Falling back to normalised elapsed-time progress.")
        use_station = False

    series_data: list[tuple[str, np.ndarray, np.ndarray]] = []
    stat_rows: list[dict[str, Any]] = []
    for sid in selected:
        df = frames[sid].copy()
        df = df[pd.to_numeric(df.get("is_outlier"), errors="coerce").fillna(0).astype(float) == 0]
        y = pd.to_numeric(df["tilt_tof_m"], errors="coerce")
        if use_station:
            x = pd.to_numeric(df["station_m"], errors="coerce")
        else:
            t = pd.to_numeric(df["time_s"], errors="coerce")
            tmin, tmax = t.min(), t.max()
            x = (t - tmin) / (tmax - tmin) * 100.0 if pd.notna(tmin) and pd.notna(tmax) and tmax > tmin else t * np.nan
        mask = x.notna() & y.notna()
        if mask.sum() < 2:
            st.caption(f"Survey {sid}: insufficient valid points for comparison.")
            continue
        xv = x[mask].to_numpy(dtype=float)
        yv = y[mask].to_numpy(dtype=float)
        order = np.argsort(xv, kind="mergesort")
        xv, yv = xv[order], yv[order]
        # Collapse duplicate x positions (e.g. repeated station marks) by mean.
        uniq_x, inv = np.unique(xv, return_inverse=True)
        if len(uniq_x) < len(xv):
            sums = np.bincount(inv, weights=yv)
            cnts = np.bincount(inv)
            yv = sums / np.maximum(cnts, 1)
            xv = uniq_x
        series_data.append((sid, xv, yv))
        d = describe_series(yv * 1000.0)
        stat_rows.append(
            {
                "Survey": sid,
                "Data": "SIMULATED" if status_by_id[sid].get("is_simulated") else "field",
                "n (outliers excluded)": d["count"],
                "Mean clearance (mm)": None if d["mean"] is None else round(d["mean"], 2),
                "Std (mm)": None if d["std"] is None else round(d["std"], 2),
                "Min (mm)": None if d["min"] is None else round(d["min"], 2),
                "Max (mm)": None if d["max"] is None else round(d["max"], 2),
                "CV %": None if d["cv_pct"] is None else round(d["cv_pct"], 3),
                "x start": round(float(xv[0]), 2),
                "x end": round(float(xv[-1]), 2),
            }
        )

    if len(series_data) < 2:
        st.caption("Not enough valid data across the selected surveys to build a comparison chart.")
        return

    if use_station:
        grid = np.linspace(min(float(s[1].min()) for s in series_data), max(float(s[1].max()) for s in series_data), 301)
        x_label = "Survey station (m, manual marks, linear interpolation)"
    else:
        grid = np.linspace(0.0, 100.0, 301)
        x_label = "Normalised elapsed-time progress (%)"
    profiles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for sid, xv, yv in series_data:
        y_grid = np.interp(grid, xv, yv)
        # Do not extrapolate: mask grid points outside the survey's own x range.
        y_grid[(grid < xv[0]) | (grid > xv[-1])] = np.nan
        profiles[sid] = (grid, y_grid)
    common.show_plot(charts.repeatability_chart(profiles, x_label), key="repeat_chart")
    common.df_table(pd.DataFrame(stat_rows))
    st.caption(
        "Outlier-flagged readings are excluded from profile statistics and the chart. Profiles are linearly interpolated onto a common grid only inside each survey's own range; "
        "no extrapolation is performed. Without an encoder or GPS, alignment depends on manual station marks or on matching elapsed time."
    )


def render(db: Database) -> None:
    survey = common.get_active_survey(db)
    common.page_header(
        "Data Analysis",
        "Data quality, display-only filtering, statistical summaries and repeatability across surveys.",
        common.survey_badges(survey),
    )
    common.show_flash()
    if survey is None:
        st.info("No survey selected. Create one in **Survey Management**.")
        return
    sid = survey["survey_id"]
    common.simulated_notice(survey)
    raw_df = db.fetch_raw_df(sid)
    proc_df = db.fetch_processed_df(sid)
    if len(proc_df) == 0:
        st.info("No processed readings for this survey yet. Record telemetry or launch the simulated feed on **Live Sensor Monitoring**.")
        return

    q = quality_summary(raw_df, proc_df)
    flags_lists = proc_df["quality_flags"].map(parse_flags)
    is_valid = pd.to_numeric(proc_df["is_valid"], errors="coerce").fillna(0).astype(bool)
    warning_only = int((is_valid & flags_lists.map(lambda fl: bool(fl) and all(f in config.WARNING_FLAGS for f in fl))).sum())

    cards = [
        {"label": "Quality score", "value": common.fmt(q["quality_score"], 1), "unit": "/ 100", "sub": "60% valid + 25% outlier-free + 15% completeness", "tone": "ok" if q["quality_score"] >= 85 else ("warn" if q["quality_score"] >= 60 else "err")},
        {"label": "Valid packets", "value": f"{q['valid_pct']:.1f}", "unit": "%", "sub": f"{q['valid_packets']} of {q['packets_received']} received packets", "tone": "ok" if q["valid_pct"] >= 90 else "warn"},
        {"label": "Invalid packets", "value": str(q["invalid_packets"]), "sub": f"{q['packets_received'] - q['valid_packets']} fully valid; any sensor failure invalidates a packet", "tone": "warn" if q["invalid_packets"] else "ok"},
        {"label": "Missing packets", "value": str(q["missing_packets"]), "sub": f"Expected {q['packets_expected']} from sequence range", "tone": "warn" if q["missing_packets"] else "ok"},
        {"label": "Outliers flagged", "value": str(q["outliers"]), "sub": "Hampel/MAD on tilt-corrected distances; original values preserved", "tone": "warn" if q["outliers"] else "ok"},
        {"label": "Warning-only packets", "value": str(warning_only), "sub": f"Sensor disagreement warnings: {q['disagreement_warnings']}", "tone": "warn" if warning_only else "ok"},
    ]
    common.render_kpis(cards, per_row=3)

    common.section("Packet data-quality timeline", "Every packet is plotted by sequence number as Valid, Warning (usable but flagged) or Invalid; sequence gaps appear as Missing packets.")
    common.show_plot(charts.quality_timeline_chart(proc_df, q["missing_sequences"]), key="da_quality_timeline")

    cols = st.columns([1.0, 1.45])
    with cols[0]:
        st.markdown("**Flag counts**")
        flag_df = _flag_summary_df(proc_df)
        if len(flag_df):
            common.df_table(flag_df)
        else:
            st.caption("No quality flags recorded.")
    with cols[1]:
        st.markdown("**Flagged packets**")
        flagged = flagged_rows(proc_df)
        if len(flagged):
            show = flagged.copy()
            show["sequence_no"] = pd.to_numeric(show["sequence_no"], errors="coerce").astype("Int64")
            for c, digits in (("time_s", 2), ("station_m", 2), ("tof_corrected_m", 4), ("ultrasonic_corrected_m", 4), ("sensor_abs_diff_m", 4), ("pitch_deg", 2), ("roll_deg", 2)):
                if c in show.columns:
                    show[c] = pd.to_numeric(show[c], errors="coerce").round(digits)
            show = show.rename(
                columns={
                    "sequence_no": "Seq",
                    "time_s": "Time (s)",
                    "station_m": "Station (m)",
                    "tof_corrected_m": "TOF (m)",
                    "ultrasonic_corrected_m": "US (m)",
                    "sensor_abs_diff_m": "|E| (m)",
                    "pitch_deg": "Pitch (deg)",
                    "roll_deg": "Roll (deg)",
                    "flags": "Flags",
                }
            )
            common.df_table(show)
        else:
            st.caption("No packets carry quality flags in this survey.")

    # ------------------------------------------------- display filter & stats
    common.section("Display filtering and statistical analysis", "The filter is applied for visualisation and statistics only; stored raw and processed readings are never modified.")
    f1, f2, f3, f4, f5 = st.columns([1.8, 1.0, 1.3, 1.2, 1.0])
    with f1:
        metric_label = st.selectbox("Metric", options=list(_METRICS.keys()), index=0, key="da_metric")
    with f2:
        method = st.selectbox("Filter", ["Median", "Average"], index=0, key="da_method")
    with f3:
        window = st.slider("Window (samples, centered)", min_value=1, max_value=25, value=5, step=2, key="da_window")
    with f4:
        mask_outliers = st.checkbox("Mask outliers before filtering", value=True, key="da_mask_outliers")
    with f5:
        axis_mode = st.selectbox("Horizontal axis", ["time", "station"], format_func=lambda m: "Elapsed time (s)" if m == "time" else "Station (m, manual marks)", index=0, key="da_axis")
    x_col, x_title, _ = x_axis_spec(proc_df, axis_mode)
    col, y_title, _ = _METRICS[metric_label]
    raw_series = pd.to_numeric(proc_df[col], errors="coerce")
    base = raw_series.copy()
    masked = 0
    if mask_outliers and "is_outlier" in proc_df.columns:
        out_mask = pd.to_numeric(proc_df["is_outlier"], errors="coerce").fillna(0).astype(float) == 1
        masked = int(out_mask.sum())
        base[out_mask] = np.nan
    filtered = smoothing(base, method=method.lower(), window=int(window))
    work = proc_df[[x_col]].copy()
    work["raw_value"] = raw_series
    work["filtered_value"] = filtered
    common.show_plot(
        charts.filtered_chart(
            work,
            x_col,
            x_title,
            raw_col="raw_value",
            filtered_col="filtered_value",
            y_title=y_title,
            title=f"{metric_label} - processed vs {method.lower()} display filter (window {int(window)})",
            raw_label="Processed (stored)",
            filtered_label=f"{method} filter, w={int(window)}" + (" (outliers masked)" if mask_outliers and masked else ""),
        ),
        key="da_filtered_chart",
    )
    stats_df = pd.DataFrame(
        [
            _stats_row(f"{metric_label} - processed", raw_series),
            _stats_row(f"{metric_label} - display filter (w={int(window)})", filtered),
            _stats_row(f"{metric_label} - processed, valid only", raw_series[is_valid]),
        ]
    )
    common.df_table(stats_df)
    if mask_outliers and masked:
        st.caption(f"{masked} outlier-flagged sample(s) were masked before filtering; they remain present in stored readings and are excluded from the filtered curve.")

    # ------------------------------------------------ all-series summary
    common.section("Consolidated statistical summary", "Derived from processed_readings using pairwise-complete observations (NaN excluded, nothing imputed).")
    summary_rows = [
        _stats_row("TOF400F calibrated distance (m)", proc_df["tof_corrected_m"]),
        _stats_row("HC-SR04 raw echo-time distance (m)", proc_df["ultrasonic_raw_m"]),
        _stats_row("HC-SR04 calibrated distance (m)", proc_df["ultrasonic_corrected_m"]),
        _stats_row("TOF400F vertical clearance (m)", proc_df["tilt_tof_m"]),
        _stats_row("HC-SR04 vertical clearance (m)", proc_df["tilt_ultrasonic_m"]),
        _stats_row("Sensor disagreement E (mm)", proc_df["sensor_diff_m"], scale=1000.0, digits=2),
        _stats_row("Absolute disagreement |E| (mm)", proc_df["sensor_abs_diff_m"], scale=1000.0, digits=2),
        _stats_row("Pitch (deg)", proc_df["pitch_deg"], digits=3),
        _stats_row("Roll (deg)", proc_df["roll_deg"], digits=3),
        _stats_row("Accel magnitude (g)", proc_df["accel_magnitude_g"], digits=4),
    ]
    common.df_table(pd.DataFrame(summary_rows))

    st.markdown("")
    _repeatability_section(db)
    common.limitations_expander()
