"""Pure engineering calculations for the ACSSLS Phase 1 sensor set.

Sensors (the only sensors in this phase):
  * TOF400F  - downward-facing optical time-of-flight ground-distance sensor (mm)
  * HC-SR04  - downward-facing ultrasonic ground-distance sensor (echo time, us)
  * MPU6050  - chassis accelerometer + gyroscope (g, deg/s)

Every function here is deterministic and side-effect free so it can be unit
tested and reused by the simulator, the ingest pipeline, the UI and reports.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, fields
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from . import config

EPS = 1e-9


@dataclass(frozen=True)
class Calibration:
    """Calibration record (all fields are *corrections* applied to raw values)."""

    id: int | None = None
    name: str = "Factory default (uncalibrated)"
    tof_scale: float = 1.0
    tof_offset_m: float = 0.0
    ultrasonic_offset_m: float = 0.0
    accel_bias_x_g: float = 0.0
    accel_bias_y_g: float = 0.0
    accel_bias_z_g: float = 0.0
    gyro_bias_x_dps: float = 0.0
    gyro_bias_y_dps: float = 0.0
    gyro_bias_z_dps: float = 0.0
    mounting_pitch_offset_deg: float = 0.0
    mounting_roll_offset_deg: float = 0.0
    sensor_separation_m: float = 0.0
    reference_temperature_c: float = config.DEFAULT_TEMPERATURE_C
    complementary_alpha: float = config.DEFAULT_COMPLEMENTARY_ALPHA
    tof_mounting: str = "Downward"
    ultrasonic_mounting: str = "Downward"
    notes: str = ""
    created_at: str | None = None
    is_active: bool = True

    @classmethod
    def field_names(cls) -> list[str]:
        return [f.name for f in fields(cls) if f.name not in {"id", "created_at", "is_active"}]

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Calibration":
        d = dict(row)

        def num(key: str, default: float) -> float:
            value = d.get(key)
            try:
                return float(value) if value is not None and value != "" else default
            except (TypeError, ValueError):
                return default

        return cls(
            id=int(d["id"]) if d.get("id") is not None else None,
            name=str(d.get("name") or "Unnamed calibration"),
            tof_scale=num("tof_scale", 1.0),
            tof_offset_m=num("tof_offset_m", 0.0),
            ultrasonic_offset_m=num("ultrasonic_offset_m", 0.0),
            accel_bias_x_g=num("accel_bias_x_g", 0.0),
            accel_bias_y_g=num("accel_bias_y_g", 0.0),
            accel_bias_z_g=num("accel_bias_z_g", 0.0),
            gyro_bias_x_dps=num("gyro_bias_x_dps", 0.0),
            gyro_bias_y_dps=num("gyro_bias_y_dps", 0.0),
            gyro_bias_z_dps=num("gyro_bias_z_dps", 0.0),
            mounting_pitch_offset_deg=num("mounting_pitch_offset_deg", 0.0),
            mounting_roll_offset_deg=num("mounting_roll_offset_deg", 0.0),
            sensor_separation_m=num("sensor_separation_m", 0.0),
            reference_temperature_c=num("reference_temperature_c", config.DEFAULT_TEMPERATURE_C),
            complementary_alpha=num("complementary_alpha", config.DEFAULT_COMPLEMENTARY_ALPHA),
            tof_mounting=str(d.get("tof_mounting") or "Downward"),
            ultrasonic_mounting=str(d.get("ultrasonic_mounting") or "Downward"),
            notes=str(d.get("notes") or ""),
            created_at=d.get("created_at"),
            is_active=bool(d.get("is_active", 1)),
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["is_active"] = int(bool(self.is_active))
        return d


# ---------------------------------------------------------------------------
# Distance calculations
# ---------------------------------------------------------------------------
def speed_of_sound_mps(temperature_c: float) -> float:
    """Temperature-dependent speed of sound in air: v = 331.3 + 0.606 * T (m/s)."""
    return 331.3 + 0.606 * float(temperature_c)


def tof_corrected_distance_m(distance_mm: float | None, calibration: Calibration) -> float | None:
    """TOF400F: convert mm -> m and apply D_corr = a * D_meas + b.

    ``a`` is ``calibration.tof_scale`` and ``b`` is ``calibration.tof_offset_m``.
    """
    if distance_mm is None:
        return None
    d = float(distance_mm)
    if not math.isfinite(d):
        return None
    return (d / 1000.0) * float(calibration.tof_scale) + float(calibration.tof_offset_m)


def ultrasonic_round_trip_distance_m(echo_time_us: float | None, temperature_c: float) -> float | None:
    """HC-SR04: D = t * v_sound / 2 with echo round-trip time in microseconds."""
    if echo_time_us is None:
        return None
    t = float(echo_time_us)
    if not math.isfinite(t):
        return None
    v = speed_of_sound_mps(temperature_c)
    return t * 1e-6 * v / 2.0


def ultrasonic_corrected_distance_m(raw_distance_m: float | None, calibration: Calibration) -> float | None:
    """Ultrasonic: D_corr = D + b_U."""
    if raw_distance_m is None or not math.isfinite(float(raw_distance_m)):
        return None
    return float(raw_distance_m) + float(calibration.ultrasonic_offset_m)


# ---------------------------------------------------------------------------
# MPU6050 orientation
# ---------------------------------------------------------------------------
def accelerometer_tilt_deg(ax_g: float, ay_g: float, az_g: float) -> tuple[float, float]:
    """Static accelerometer-based body pitch and roll (degrees).

    Axis convention (documented in docs/calibration.md):
      pitch = atan2(-ax, sqrt(ay^2 + az^2))   (nose-up positive, rotation about Y)
      roll  = atan2(ay, az)                   (right-side-down positive, rotation about X)
    """
    ax, ay, az = float(ax_g), float(ay_g), float(az_g)
    if not all(math.isfinite(v) for v in (ax, ay, az)):
        return float("nan"), float("nan")
    if abs(ax) + abs(ay) + abs(az) < EPS:
        return 0.0, 0.0
    pitch = math.degrees(math.atan2(-ax, math.hypot(ay, az)))
    roll = math.degrees(math.atan2(ay, az))
    return pitch, roll


def complementary_filter_step(
    prev_pitch_deg: float,
    prev_roll_deg: float,
    accel_pitch_deg: float,
    accel_roll_deg: float,
    gyro_x_dps: float,
    gyro_y_dps: float,
    dt_s: float,
    alpha: float = config.DEFAULT_COMPLEMENTARY_ALPHA,
) -> tuple[float, float]:
    """One step of the complementary filter.

    theta_t = alpha * (theta_prev + omega * dt) + (1 - alpha) * theta_acc

    With the documented convention the pitch rate is gyro Y and the roll rate
    is gyro X. ``alpha`` defaults to 0.98 and is a tuning starting point.
    """
    a = min(max(float(alpha), 0.0), 1.0)
    dt = min(max(float(dt_s), 0.0), 10.0)
    pitch_pred = float(prev_pitch_deg) + float(gyro_y_dps) * dt
    roll_pred = float(prev_roll_deg) + float(gyro_x_dps) * dt
    pitch = a * pitch_pred + (1.0 - a) * float(accel_pitch_deg)
    roll = a * roll_pred + (1.0 - a) * float(accel_roll_deg)
    return pitch, roll


def effective_mounting_angles_deg(
    pitch_deg: float, roll_deg: float, calibration: Calibration
) -> tuple[float, float]:
    """Add sensor-to-rover mounting alignment offsets to body angles."""
    return (
        float(pitch_deg) + float(calibration.mounting_pitch_offset_deg),
        float(roll_deg) + float(calibration.mounting_roll_offset_deg),
    )


def tilt_corrected_vertical_distance_m(
    distance_m: float | None, pitch_deg: float | None, roll_deg: float | None
) -> float | None:
    """D_vertical = D * cos(pitch) * cos(roll) for a downward body-aligned sensor."""
    if distance_m is None or pitch_deg is None or roll_deg is None:
        return None
    d = float(distance_m)
    p = float(pitch_deg)
    r = float(roll_deg)
    if not all(math.isfinite(v) for v in (d, p, r)):
        return None
    return d * math.cos(math.radians(p)) * math.cos(math.radians(r))


# ---------------------------------------------------------------------------
# Sensor comparison and ground elevation
# ---------------------------------------------------------------------------
def sensor_disagreement(tof_corrected_m: float | None, ultrasonic_corrected_m: float | None) -> dict[str, float | None]:
    """E = D_U,c - D_TOF,c, absolute disagreement and percentage relative to TOF.

    Zero-denominator protection: when |TOF| < 1e-6 m the percentage is None
    (not a fabricated number) and a flag is raised by the caller.
    """
    if tof_corrected_m is None or ultrasonic_corrected_m is None:
        return {
            "difference_m": None,
            "abs_difference_m": None,
            "percent_difference": None,
            "abs_percent_difference": None,
        }
    t = float(tof_corrected_m)
    u = float(ultrasonic_corrected_m)
    if not (math.isfinite(t) and math.isfinite(u)):
        return {
            "difference_m": None,
            "abs_difference_m": None,
            "percent_difference": None,
            "abs_percent_difference": None,
        }
    diff = u - t
    abs_diff = abs(diff)
    if abs(t) < 1e-6:
        pct = None
        abs_pct = None
    else:
        pct = diff / t * 100.0
        abs_pct = abs_diff / abs(t) * 100.0
    return {
        "difference_m": diff,
        "abs_difference_m": abs_diff,
        "percent_difference": pct,
        "abs_percent_difference": abs_pct,
    }


def ground_elevation_m(sensor_reference_elevation_m: float, vertical_distance_m: float) -> float:
    """Z_ground = Z_sensor - D_vertical. Only valid if Z_sensor is independently known."""
    return float(sensor_reference_elevation_m) - float(vertical_distance_m)


def relative_clearance_variation_m(vertical_distance_m: pd.Series) -> pd.Series:
    """Change in ground clearance relative to the series median (relative profile)."""
    s = pd.to_numeric(vertical_distance_m, errors="coerce").astype(float)
    if s.notna().sum() == 0:
        return s
    return s - s.median()


# ---------------------------------------------------------------------------
# Calibration helpers
# ---------------------------------------------------------------------------
def two_point_calibration(
    reference_1: float, measured_1: float, reference_2: float, measured_2: float
) -> tuple[float, float]:
    """Solve reference = scale * measured + offset from two reference measurements.

    Returns (scale, offset). Raises ValueError when the two measured values are
    identical (the scale is not identifiable).
    """
    r1, m1, r2, m2 = float(reference_1), float(measured_1), float(reference_2), float(measured_2)
    if not all(math.isfinite(v) for v in (r1, m1, r2, m2)):
        raise ValueError("All four reference/measured values must be finite numbers.")
    if abs(m2 - m1) < 1e-12:
        raise ValueError("Measured values must differ to determine a scale factor.")
    scale = (r2 - r1) / (m2 - m1)
    offset = r1 - scale * m1
    return scale, offset


def single_point_offset(reference_m: float, measured_m: float) -> float:
    """Offset correction b = reference - measured (used for the ultrasonic sensor)."""
    return float(reference_m) - float(measured_m)


def estimate_mpu_bias(samples: pd.DataFrame, level_z_g: float = 1.0) -> dict[str, float]:
    """Estimate MPU6050 accelerometer and gyroscope biases from stationary samples.

    Assumption: the rover is stationary and level with the sensor Z axis up when
    the samples are captured. Accelerometer Z bias is therefore mean(az) - 1 g;
    X/Y biases and all gyro biases are simple means. Returns correction values.
    """
    cols = [
        "accel_x_g",
        "accel_y_g",
        "accel_z_g",
        "gyro_x_dps",
        "gyro_y_dps",
        "gyro_z_dps",
    ]
    if samples is None or len(samples) == 0:
        raise ValueError("No samples supplied for MPU6050 bias estimation.")
    missing = [c for c in cols if c not in samples.columns]
    if missing:
        raise ValueError(f"Missing columns for MPU bias estimation: {', '.join(missing)}")
    values = samples[cols].apply(pd.to_numeric, errors="coerce").dropna()
    if len(values) == 0:
        raise ValueError("No valid MPU6050 samples after removing missing values.")
    return {
        "accel_bias_x_g": float(values["accel_x_g"].mean()),
        "accel_bias_y_g": float(values["accel_y_g"].mean()),
        "accel_bias_z_g": float(values["accel_z_g"].mean() - level_z_g),
        "gyro_bias_x_dps": float(values["gyro_x_dps"].mean()),
        "gyro_bias_y_dps": float(values["gyro_y_dps"].mean()),
        "gyro_bias_z_dps": float(values["gyro_z_dps"].mean()),
    }


# ---------------------------------------------------------------------------
# Manual station association (no encoder / GPS / absolute positioning)
# ---------------------------------------------------------------------------
def interpolate_station(sequence: int, marks: Sequence[tuple[int, float]]) -> float | None:
    """Linearly interpolate an independently measured station mark.

    Marks are (sequence_no, station_m) pairs. Returns None outside the marked
    range so the application never extrapolates a position that was not measured.
    """
    if not marks:
        return None
    ordered = sorted((int(s), float(p)) for s, p in marks)
    seq = int(sequence)
    if seq < ordered[0][0] or seq > ordered[-1][0]:
        return None
    if len(ordered) == 1:
        return ordered[0][1] if seq == ordered[0][0] else None
    for (s0, p0), (s1, p1) in zip(ordered, ordered[1:]):
        if s0 <= seq <= s1:
            if s1 == s0:
                return p1
            frac = (seq - s0) / (s1 - s0)
            return p0 + frac * (p1 - p0)
    return None


def assign_manual_stations(sequences: pd.Series, marks: Sequence[tuple[int, float]]) -> pd.Series:
    """Vectorised version of :func:`interpolate_station` (NaN outside marks)."""
    if marks is None or len(marks) == 0:
        return pd.Series(np.nan, index=sequences.index, dtype=float)
    ordered = sorted((int(s), float(p)) for s, p in marks)
    xs = np.array([s for s, _ in ordered], dtype=float)
    ys = np.array([p for _, p in ordered], dtype=float)
    seq_arr = pd.to_numeric(sequences, errors="coerce").to_numpy(dtype=float)
    result = np.full(len(seq_arr), np.nan, dtype=float)
    if len(ordered) == 1:
        result[seq_arr == xs[0]] = ys[0]
    else:
        mask = (seq_arr >= xs[0]) & (seq_arr <= xs[-1]) & np.isfinite(seq_arr)
        if mask.any():
            result[mask] = np.interp(seq_arr[mask], xs, ys)
    return pd.Series(result, index=sequences.index, dtype=float)
