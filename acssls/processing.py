"""Sensor processing pipeline: raw packet -> engineering parameters + quality flags.

Pure functions so the same logic is used for live ingest, reprocessing with a
new calibration record and unit tests.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from . import config
from .calculations import (
    Calibration,
    accelerometer_tilt_deg,
    complementary_filter_step,
    effective_mounting_angles_deg,
    sensor_disagreement,
    tilt_corrected_vertical_distance_m,
    tof_corrected_distance_m,
    ultrasonic_corrected_distance_m,
    ultrasonic_round_trip_distance_m,
)
from .telemetry import TelemetryPacket


@dataclass
class FusionState:
    """State carried between consecutive packets for the complementary filter."""

    prev_pitch_deg: float | None = None
    prev_roll_deg: float | None = None
    prev_timestamp_ms: int | None = None

    @property
    def has_prev(self) -> bool:
        return self.prev_pitch_deg is not None and self.prev_roll_deg is not None and self.prev_timestamp_ms is not None


def parse_flags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(f) for f in raw]
    try:
        parsed = json.loads(raw)
        return [str(f) for f in parsed] if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def flags_to_json(flags: list[str]) -> str:
    return json.dumps(sorted(set(flags)))


def is_warning_only(flags: list[str]) -> bool:
    return bool(flags) and all(f in config.WARNING_FLAGS for f in flags)


def process_packet(
    packet: TelemetryPacket,
    calibration: Calibration,
    state: FusionState | None = None,
    *,
    first_timestamp_ms: int | None = None,
    is_simulated: bool = False,
    processed_at: str | None = None,
) -> tuple[dict[str, Any], FusionState]:
    """Convert one raw telemetry packet into a processed reading.

    Invalid or missing sensor values are never replaced with fabricated data:
    the affected engineering outputs are stored as NULL and explained by flags.
    """
    state = state or FusionState()
    ts = int(packet.timestamp_ms)
    first_ts = int(first_timestamp_ms) if first_timestamp_ms is not None else ts
    time_s = (ts - first_ts) / 1000.0
    flags: list[str] = []

    # ---------------- TOF400F ----------------
    tof_valid = False
    raw_tof = packet.tof_distance_mm
    tof_status = (packet.tof_status or "").strip().lower()
    if raw_tof is None:
        flags.append(config.FLAG_TOF_MISSING)
    elif not math.isfinite(float(raw_tof)):
        flags.append(config.FLAG_TOF_OUT_OF_RANGE)
    if tof_status != "valid":
        flags.append(config.FLAG_TOF_INVALID_STATUS)
    if raw_tof is not None and math.isfinite(float(raw_tof)):
        in_range = config.TOF_MIN_MM <= float(raw_tof) <= config.TOF_MAX_MM
        if not in_range:
            flags.append(config.FLAG_TOF_OUT_OF_RANGE)
        if tof_status == "valid" and in_range:
            tof_valid = True
    tof_corrected: float | None = None
    if tof_valid:
        tof_corrected = tof_corrected_distance_m(float(raw_tof), calibration)

    # ---------------- HC-SR04 ----------------
    u_valid = False
    raw_u_m: float | None = None
    echo_us = packet.ultrasonic_echo_time_us
    dist_cm = packet.ultrasonic_distance_cm
    u_status = (packet.ultrasonic_status or "").strip().lower()
    if echo_us is not None and math.isfinite(float(echo_us)):
        raw_u_m = ultrasonic_round_trip_distance_m(float(echo_us), calibration.reference_temperature_c)
    elif dist_cm is not None and math.isfinite(float(dist_cm)):
        raw_u_m = float(dist_cm) / 100.0
    if raw_u_m is None or not math.isfinite(raw_u_m):
        flags.append(config.FLAG_U_MISSING)
    if u_status != "valid":
        flags.append(config.FLAG_U_INVALID_STATUS)
    if raw_u_m is not None and math.isfinite(raw_u_m):
        u_min_m = config.ULTRASONIC_MIN_CM / 100.0
        u_max_m = config.ULTRASONIC_MAX_CM / 100.0
        in_range_u = u_min_m <= raw_u_m <= u_max_m
        if not in_range_u:
            flags.append(config.FLAG_U_OUT_OF_RANGE)
        if u_status == "valid" and in_range_u:
            u_valid = True
    u_corrected: float | None = None
    if u_valid and raw_u_m is not None:
        u_corrected = ultrasonic_corrected_distance_m(raw_u_m, calibration)

    # ---------------- MPU6050 ----------------
    mpu_finite = all(
        math.isfinite(float(v))
        for v in (
            packet.accel_x_g,
            packet.accel_y_g,
            packet.accel_z_g,
            packet.gyro_x_dps,
            packet.gyro_y_dps,
            packet.gyro_z_dps,
        )
    )
    ax_c = float(packet.accel_x_g) - calibration.accel_bias_x_g if mpu_finite else float("nan")
    ay_c = float(packet.accel_y_g) - calibration.accel_bias_y_g if mpu_finite else float("nan")
    az_c = float(packet.accel_z_g) - calibration.accel_bias_z_g if mpu_finite else float("nan")
    gx_c = float(packet.gyro_x_dps) - calibration.gyro_bias_x_dps if mpu_finite else float("nan")
    gy_c = float(packet.gyro_y_dps) - calibration.gyro_bias_y_dps if mpu_finite else float("nan")
    gz_c = float(packet.gyro_z_dps) - calibration.gyro_bias_z_dps if mpu_finite else float("nan")

    accel_mag_g = math.sqrt(ax_c * ax_c + ay_c * ay_c + az_c * az_c) if mpu_finite else float("nan")
    mpu_valid = (
        mpu_finite
        and max(abs(ax_c), abs(ay_c), abs(az_c)) <= config.ACCEL_FULL_SCALE_G
        and max(abs(gx_c), abs(gy_c), abs(gz_c)) <= config.GYRO_FULL_SCALE_DPS
    )
    if not mpu_valid:
        flags.append(config.FLAG_MPU_OUT_OF_RANGE)

    pitch_acc: float | None = None
    roll_acc: float | None = None
    pitch_fused: float | None = None
    roll_fused: float | None = None
    next_state = state

    if mpu_valid:
        pitch_acc, roll_acc = accelerometer_tilt_deg(ax_c, ay_c, az_c)
        if state.has_prev:
            dt = (ts - int(state.prev_timestamp_ms)) / 1000.0
            if dt <= 0:
                dt = 0.0
            pitch_fused, roll_fused = complementary_filter_step(
                float(state.prev_pitch_deg),
                float(state.prev_roll_deg),
                pitch_acc,
                roll_acc,
                gx_c,
                gy_c,
                dt,
                calibration.complementary_alpha,
            )
        else:
            pitch_fused, roll_fused = pitch_acc, roll_acc
        next_state = FusionState(prev_pitch_deg=pitch_fused, prev_roll_deg=roll_fused, prev_timestamp_ms=ts)

    # ---------------- Tilt-corrected vertical ground clearance ----------------
    tilt_tof: float | None = None
    tilt_u: float | None = None
    if mpu_valid and pitch_fused is not None and roll_fused is not None:
        eff_pitch, eff_roll = effective_mounting_angles_deg(pitch_fused, roll_fused, calibration)
        if tof_corrected is not None:
            tilt_tof = tilt_corrected_vertical_distance_m(tof_corrected, eff_pitch, eff_roll)
        if u_corrected is not None:
            tilt_u = tilt_corrected_vertical_distance_m(u_corrected, eff_pitch, eff_roll)

    # ---------------- Sensor comparison ----------------
    disagreement = sensor_disagreement(tof_corrected, u_corrected)
    if disagreement["abs_difference_m"] is not None:
        if disagreement["abs_difference_m"] > config.DISAGREEMENT_WARN_M:
            flags.append(config.FLAG_DISAGREEMENT)

    is_valid = bool(tof_valid and u_valid and mpu_valid)

    processed: dict[str, Any] = {
        "survey_id": packet.survey_id,
        "device_id": packet.device_id,
        "sequence_no": int(packet.sequence),
        "timestamp_ms": ts,
        "time_s": time_s,
        "station_m": packet.station_m,
        "tof_corrected_m": tof_corrected,
        "ultrasonic_raw_m": raw_u_m,
        "ultrasonic_corrected_m": u_corrected,
        "tilt_tof_m": tilt_tof,
        "tilt_ultrasonic_m": tilt_u,
        "sensor_diff_m": disagreement["difference_m"],
        "sensor_abs_diff_m": disagreement["abs_difference_m"],
        "sensor_pct_diff": disagreement["percent_difference"],
        "pitch_deg": pitch_fused,
        "roll_deg": roll_fused,
        "pitch_acc_deg": pitch_acc,
        "roll_acc_deg": roll_acc,
        "accel_x_g": ax_c if mpu_finite else None,
        "accel_y_g": ay_c if mpu_finite else None,
        "accel_z_g": az_c if mpu_finite else None,
        "gyro_x_dps": gx_c if mpu_finite else None,
        "gyro_y_dps": gy_c if mpu_finite else None,
        "gyro_z_dps": gz_c if mpu_finite else None,
        "accel_magnitude_g": accel_mag_g if mpu_finite else None,
        "is_valid": int(is_valid),
        "is_outlier": 0,
        "flags": _unique(flags),
        "calibration_id": calibration.id,
        "is_simulated": int(bool(is_simulated)),
        "processed_at": processed_at,
    }
    return processed, next_state


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def compute_outlier_mask(
    df: pd.DataFrame,
    window: int = config.OUTLIER_WINDOW,
    min_periods: int = config.OUTLIER_MIN_PERIODS,
    threshold: float = config.OUTLIER_THRESHOLD,
    floor_m: float = config.OUTLIER_MAD_FLOOR_M,
) -> pd.Series:
    """Rolling Hampel-style outlier detection on tilt-corrected sensor distances.

    A reading is an outlier when its deviation from the local rolling median
    exceeds max(threshold * 1.4826 * MAD, floor_m). Outliers are only *flagged*;
    the original measurements remain untouched.
    """
    if df is None or len(df) == 0:
        return pd.Series(dtype=bool)
    mask = pd.Series(False, index=df.index, dtype=bool)
    for col in ("tilt_tof_m", "tilt_ultrasonic_m"):
        if col not in df.columns:
            continue
        s = pd.to_numeric(df[col], errors="coerce").astype(float)
        if int(s.notna().sum()) < min_periods:
            continue
        med = s.rolling(window=window, center=True, min_periods=min_periods).median()
        dev = (s - med).abs()
        mad = dev.rolling(window=window, center=True, min_periods=min_periods).median()
        limit = np.maximum(threshold * 1.4826 * mad.to_numpy(dtype=float), floor_m)
        flagged = (dev > limit) & s.notna() & med.notna()
        mask = mask | flagged.fillna(False)
    return mask.astype(bool)
