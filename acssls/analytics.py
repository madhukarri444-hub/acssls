"""Derived analytics: data quality, statistics, vibration and repeatability."""
from __future__ import annotations

import math
from collections import Counter
from typing import Any, Iterable

import numpy as np
import pandas as pd

from . import config
from .processing import parse_flags


def flag_counts(proc_df: pd.DataFrame | None) -> dict[str, int]:
    counter: Counter[str] = Counter()
    if proc_df is None or len(proc_df) == 0 or "quality_flags" not in proc_df.columns:
        return {}
    for raw in proc_df["quality_flags"]:
        for flag in parse_flags(raw):
            counter[flag] += 1
    return dict(counter)


def missing_sequences(raw_df: pd.DataFrame | None) -> list[int]:
    if raw_df is None or len(raw_df) == 0 or "sequence_no" not in raw_df.columns:
        return []
    seqs = sorted({int(s) for s in pd.to_numeric(raw_df["sequence_no"], errors="coerce").dropna()})
    if not seqs:
        return []
    present = set(seqs)
    return [s for s in range(seqs[0], seqs[-1] + 1) if s not in present]


def quality_summary(raw_df: pd.DataFrame | None, proc_df: pd.DataFrame | None) -> dict[str, Any]:
    """Consolidated data-quality metrics for a survey."""
    n_raw = 0 if raw_df is None else len(raw_df)
    n_proc = 0 if proc_df is None else len(proc_df)
    flags = flag_counts(proc_df)
    missing = missing_sequences(raw_df)
    received = n_raw
    if received:
        seqs = pd.to_numeric(raw_df["sequence_no"], errors="coerce").dropna()
        expected = int(seqs.max() - seqs.min() + 1) if len(seqs) else received
    else:
        expected = 0
    missing_count = len(missing)

    def count_notna(col: str) -> int:
        if proc_df is None or len(proc_df) == 0 or col not in proc_df.columns:
            return 0
        return int(pd.to_numeric(proc_df[col], errors="coerce").notna().sum())

    valid_packets = 0
    outliers = 0
    if proc_df is not None and len(proc_df):
        if "is_valid" in proc_df.columns:
            valid_packets = int(pd.to_numeric(proc_df["is_valid"], errors="coerce").fillna(0).astype(bool).sum())
        if "is_outlier" in proc_df.columns:
            outliers = int(pd.to_numeric(proc_df["is_outlier"], errors="coerce").fillna(0).astype(bool).sum())
    invalid_packets = max(n_proc - valid_packets, 0)
    valid_pct = (valid_packets / n_proc * 100.0) if n_proc else 0.0
    # Heuristic 0-100 quality score: valid readings 60%, outlier-free 25%, completeness 15%.
    if n_proc:
        completeness = (1.0 - missing_count / expected) if expected else 1.0
        outlier_component = 1.0 - outliers / n_proc
        score = 0.60 * (valid_pct / 100.0) + 0.25 * outlier_component + 0.15 * max(completeness, 0.0)
        score = round(max(0.0, min(1.0, score)) * 100.0, 1)
    else:
        score = 0.0

    return {
        "packets_received": received,
        "packets_expected": expected,
        "missing_packets": missing_count,
        "missing_sequences": missing,
        "valid_packets": valid_packets,
        "invalid_packets": invalid_packets,
        "valid_pct": round(valid_pct, 2),
        "tof_valid": count_notna("tof_corrected_m"),
        "ultrasonic_valid": count_notna("ultrasonic_corrected_m"),
        "mpu_valid": count_notna("pitch_deg"),
        "outliers": outliers,
        "disagreement_warnings": int(flags.get(config.FLAG_DISAGREEMENT, 0)),
        "flags": flags,
        "quality_score": score,
    }


def describe_series(values: pd.Series | Iterable[float] | None) -> dict[str, float | int | None]:
    s = pd.to_numeric(pd.Series(values) if not isinstance(values, pd.Series) else values, errors="coerce").dropna()
    n = int(len(s))
    if n == 0:
        return {
            "count": 0,
            "mean": None,
            "std": None,
            "min": None,
            "max": None,
            "median": None,
            "p95": None,
            "cv_pct": None,
            "range": None,
        }
    mean = float(s.mean())
    std = float(s.std(ddof=1)) if n > 1 else 0.0
    return {
        "count": n,
        "mean": mean,
        "std": std,
        "min": float(s.min()),
        "max": float(s.max()),
        "median": float(s.median()),
        "p95": float(s.quantile(0.95)),
        "cv_pct": (std / abs(mean) * 100.0) if abs(mean) > 1e-12 else None,
        "range": float(s.max() - s.min()),
    }


def smoothing(series: pd.Series, method: str = "median", window: int = 5) -> pd.Series:
    """Optional display filter. Never modifies stored readings."""
    s = pd.to_numeric(series, errors="coerce").astype(float)
    w = max(int(window), 1)
    if w == 1 or len(s) == 0:
        return s
    rolling = s.rolling(window=w, center=True, min_periods=1)
    if method == "average":
        return rolling.mean()
    return rolling.median()


def vibration_metrics(proc_df: pd.DataFrame | None) -> dict[str, float | None]:
    """Vibration indicators derived from the corrected accelerometer/gyroscope."""
    if proc_df is None or len(proc_df) == 0:
        return {"accel_mag_mean_g": None, "accel_mag_std_g": None, "vib_rms_g": None, "vib_peak_g": None, "gyro_rms_dps": None, "gyro_peak_dps": None}
    df = proc_df
    out: dict[str, float | None] = {}
    if all(c in df.columns for c in ("accel_x_g", "accel_y_g", "accel_z_g")):
        ax = pd.to_numeric(df["accel_x_g"], errors="coerce")
        ay = pd.to_numeric(df["accel_y_g"], errors="coerce")
        az = pd.to_numeric(df["accel_z_g"], errors="coerce")
        mag = np.sqrt(ax * ax + ay * ay + az * az)
        if mag.notna().any():
            out["accel_mag_mean_g"] = float(mag.mean())
            out["accel_mag_std_g"] = float(mag.std(ddof=1)) if int(mag.notna().sum()) > 1 else 0.0
            residual = mag - mag.rolling(window=11, center=True, min_periods=3).mean()
            out["vib_rms_g"] = float(np.sqrt((residual ** 2).dropna().mean())) if residual.notna().any() else None
            out["vib_peak_g"] = float(residual.abs().max()) if residual.notna().any() else None
        else:
            out.update(accel_mag_mean_g=None, accel_mag_std_g=None, vib_rms_g=None, vib_peak_g=None)
    else:
        out.update(accel_mag_mean_g=None, accel_mag_std_g=None, vib_rms_g=None, vib_peak_g=None)
    if all(c in df.columns for c in ("gyro_x_dps", "gyro_y_dps", "gyro_z_dps")):
        gx = pd.to_numeric(df["gyro_x_dps"], errors="coerce")
        gy = pd.to_numeric(df["gyro_y_dps"], errors="coerce")
        gz = pd.to_numeric(df["gyro_z_dps"], errors="coerce")
        gmag = np.sqrt(gx * gx + gy * gy + gz * gz)
        if gmag.notna().any():
            out["gyro_rms_dps"] = float(np.sqrt((gmag ** 2).dropna().mean()))
            out["gyro_peak_dps"] = float(gmag.max())
        else:
            out.update(gyro_rms_dps=None, gyro_peak_dps=None)
    else:
        out.update(gyro_rms_dps=None, gyro_peak_dps=None)
    return out


def flagged_rows(proc_df: pd.DataFrame | None) -> pd.DataFrame:
    """Rows carrying at least one quality flag (excluding clean rows)."""
    if proc_df is None or len(proc_df) == 0 or "quality_flags" not in proc_df.columns:
        return pd.DataFrame()
    flags_lists = proc_df["quality_flags"].map(parse_flags)
    mask = flags_lists.map(bool)
    if not mask.any():
        return pd.DataFrame()
    out = proc_df.loc[mask].copy()
    out["flags"] = flags_lists[mask].map(lambda fl: ", ".join(config.FLAG_LABELS.get(f, f) for f in fl))
    cols = [c for c in ("sequence_no", "time_s", "station_m", "tof_corrected_m", "ultrasonic_corrected_m", "sensor_abs_diff_m", "pitch_deg", "roll_deg", "flags") if c in out.columns]
    return out[cols]


def has_station_data(df: pd.DataFrame | None) -> bool:
    return bool(df is not None and len(df) > 0 and "station_m" in df.columns and pd.to_numeric(df["station_m"], errors="coerce").notna().any())


def x_axis_spec(df: pd.DataFrame | None, mode: str = "time") -> tuple[str, str, str]:
    """Return (column, axis title, short unit) for the requested x-axis mode."""
    if mode == "station" and has_station_data(df):
        return "station_m", "Survey station (m, manual marks)", "m"
    return "time_s", "Elapsed survey time (s)", "s"


def survey_progress(survey: dict[str, Any] | None, proc_df: pd.DataFrame | None) -> dict[str, Any]:
    """Progress estimate from independently measured station marks, else time/readings."""
    if survey is None:
        return {"fraction": 0.0, "mode": "none", "label": "No survey selected"}
    start_s = float(survey.get("start_station_m") or 0.0)
    end_s = float(survey.get("end_station_m") or config.NOMINAL_SPAN_M)
    span = end_s - start_s
    if proc_df is not None and len(proc_df) and has_station_data(proc_df):
        station = pd.to_numeric(proc_df["station_m"], errors="coerce").dropna()
        if len(station) and span > 0:
            frac = (float(station.max()) - start_s) / span
            return {
                "fraction": float(min(max(frac, 0.0), 1.0)),
                "mode": "station",
                "label": f"Latest measured station {float(station.max()):.2f} m of {end_s:.1f} m span",
                "latest_station_m": float(station.max()),
            }
    elapsed = float(pd.to_numeric(proc_df["time_s"], errors="coerce").max()) if proc_df is not None and len(proc_df) and "time_s" in proc_df.columns else 0.0
    return {
        "fraction": None,
        "mode": "time",
        "label": f"Elapsed survey time {elapsed:.1f} s - {0 if proc_df is None else len(proc_df)} readings (no station marks: progress along span not measurable)",
        "elapsed_s": elapsed,
    }
