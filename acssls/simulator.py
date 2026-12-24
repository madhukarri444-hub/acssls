"""Deterministic SIMULATED telemetry generator.

Every packet produced here is synthetic and clearly marked as simulated.
It exists so the application can be developed, demonstrated and tested
offline (Stage 1 of the development plan). It never replaces real hardware.

The generator is calibration-aware: raw values are synthesised so that applying
the supplied calibration record recovers the underlying "true" quantity. This
lets the calibration and reprocessing workflows be exercised end to end.
"""
from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from .calculations import Calibration, speed_of_sound_mps
from .telemetry import TelemetryPacket

G0 = 9.80665


def _true_clearance_m(t: float, variant: int = 0) -> float:
    bump_center = 7.4 + 0.35 * variant
    bump = 0.035 * math.exp(-(((t - bump_center) / 0.55) ** 2))
    return (
        0.850
        + 0.022 * math.sin(0.42 * t + 0.5 * variant)
        + 0.012 * math.sin(1.05 * t + 0.4)
        + bump
    )


def _true_attitude_deg(t: float, variant: int = 0) -> tuple[float, float, float, float]:
    """Return (pitch, roll, d_pitch_dt, d_roll_dt) in degrees and deg/s."""
    p_phase = 0.3 + 0.25 * variant
    pitch = 2.5 * math.sin(0.55 * t + p_phase) + 0.8 * math.sin(1.7 * t) + 0.3 * variant
    dpitch = 2.5 * 0.55 * math.cos(0.55 * t + p_phase) + 0.8 * 1.7 * math.cos(1.7 * t)
    roll = 1.2 * math.sin(0.40 * t + 0.8) + 0.5 * math.sin(1.3 * t + 0.2 * variant)
    droll = 1.2 * 0.40 * math.cos(0.40 * t + 0.8) + 0.5 * 1.3 * math.cos(1.3 * t + 0.2 * variant)
    return pitch, roll, dpitch, droll


def generate_simulated_packets(
    survey_id: str,
    *,
    device_id: str = "SIM_ROVER_01",
    calibration: Calibration | None = None,
    span_m: float = 20.0,
    speed_mps: float = 1.25,
    interval_s: float = 0.1,
    seed: int = 42,
    include_faults: bool = True,
    sequence_start: int = 0,
    timestamp_start_ms: int | None = None,
    profile_variant: int = 0,
) -> list[TelemetryPacket]:
    """Generate a full simulated survey run as a list of TelemetryPacket.

    Includes gentle terrain undulation, a local clearance feature, rover
    pitch/roll motion, accelerometer vibration noise and realistic sensor
    bias/noise. With ``include_faults`` it also injects a few invalid readings,
    one outlier spike and three missing packets so quality analysis can be
    demonstrated.
    """
    cal = calibration or Calibration()
    rng = np.random.default_rng(seed)
    interval_s = float(interval_s)
    speed_mps = float(speed_mps)
    if interval_s <= 0:
        raise ValueError("interval_s must be positive")
    duration_s = float(span_m) / speed_mps
    n_steps = int(round(duration_s / interval_s)) + 1
    if timestamp_start_ms is None:
        timestamp_start_ms = int(time.time() * 1000)
    v_sound = speed_of_sound_mps(cal.reference_temperature_c)
    tof_scale = cal.tof_scale if abs(cal.tof_scale) > 1e-9 else 1.0

    fault_map: dict[int, str] = {}
    missing_idx: set[int] = set()
    if include_faults:
        def idx(frac: float) -> int:
            return max(1, min(n_steps - 2, int(round(frac * (n_steps - 1)))))

        fault_map[idx(0.16)] = "tof_invalid"
        fault_map[idx(0.18)] = "tof_out_of_range"
        fault_map[idx(0.44)] = "ultrasonic_timeout"
        fault_map[idx(0.59)] = "tof_outlier"
        missing_idx.add(idx(0.37))
        missing_idx.add(idx(0.37) + 1)
        missing_idx.add(idx(0.81))
        fault_map = {k: v for k, v in fault_map.items() if k not in missing_idx}

    packets: list[TelemetryPacket] = []
    for i in range(n_steps):
        if i in missing_idx:
            continue
        t = i * interval_s
        station_t = min(max(t * speed_mps, 0.0), float(span_m))
        clearance = _true_clearance_m(t, profile_variant)
        pitch, roll, dpitch, droll = _true_attitude_deg(t, profile_variant)
        p_rad, r_rad = math.radians(pitch), math.radians(roll)

        # --- "True" chassis acceleration (g units) with vibration excitation ---
        ax_true = -math.sin(p_rad)
        ay_true = math.sin(r_rad) * math.cos(p_rad)
        az_true = math.cos(p_rad) * math.cos(r_rad)
        vib_phase = 2.0 * math.pi * 13.0 * t
        ax_true += 0.012 * math.sin(vib_phase)
        ay_true += 0.010 * math.sin(vib_phase + 1.1)
        az_true += 0.014 * math.sin(vib_phase + 2.3)

        # Raw = true + sensor bias (calibration bias is the correction subtracted later)
        ax_raw = ax_true + cal.accel_bias_x_g + float(rng.normal(0.0, 0.0020))
        ay_raw = ay_true + cal.accel_bias_y_g + float(rng.normal(0.0, 0.0020))
        az_raw = az_true + cal.accel_bias_z_g + float(rng.normal(0.0, 0.0020))

        gyro_y_true = dpitch                      # pitch rate about Y
        gyro_x_true = droll                       # roll rate about X
        gyro_z_true = 0.8 * math.sin(0.9 * t)     # small yaw jitter
        gx_raw = gyro_x_true + cal.gyro_bias_x_dps + float(rng.normal(0.0, 0.05))
        gy_raw = gyro_y_true + cal.gyro_bias_y_dps + float(rng.normal(0.0, 0.05))
        gz_raw = gyro_z_true + cal.gyro_bias_z_dps + float(rng.normal(0.0, 0.05))

        # --- TOF400F (raw mm) ---
        tof_true_m = clearance
        tof_raw_mm = (tof_true_m - cal.tof_offset_m) / tof_scale * 1000.0 + float(rng.normal(0.0, 0.8))
        tof_status = "valid"

        # --- HC-SR04 (echo round-trip) ---
        u_true_m = clearance
        u_raw_m = u_true_m - cal.ultrasonic_offset_m + float(rng.normal(0.0, 0.0012))
        echo_time_us = 2.0 * u_raw_m / v_sound * 1e6
        u_distance_cm = u_raw_m * 100.0
        u_status = "valid"

        fault = fault_map.get(i)
        if fault == "tof_invalid":
            tof_raw_mm = None
            tof_status = "invalid"
        elif fault == "tof_out_of_range":
            tof_raw_mm = 5200.0
            tof_status = "valid"
        elif fault == "tof_outlier":
            if tof_raw_mm is not None:
                tof_raw_mm += 120.0
        elif fault == "ultrasonic_timeout":
            echo_time_us = None
            u_distance_cm = None
            u_status = "timeout"

        packets.append(
            TelemetryPacket(
                survey_id=survey_id,
                device_id=device_id,
                sequence=sequence_start + i,
                timestamp_ms=int(timestamp_start_ms + i * interval_s * 1000.0),
                tof_distance_mm=None if tof_raw_mm is None else round(float(tof_raw_mm), 1),
                tof_status=tof_status,
                ultrasonic_distance_cm=None if u_distance_cm is None else round(float(u_distance_cm), 2),
                ultrasonic_echo_time_us=None if echo_time_us is None else round(float(echo_time_us), 1),
                ultrasonic_status=u_status,
                accel_x_g=round(float(ax_raw), 5),
                accel_y_g=round(float(ay_raw), 5),
                accel_z_g=round(float(az_raw), 5),
                gyro_x_dps=round(float(gx_raw), 4),
                gyro_y_dps=round(float(gy_raw), 4),
                gyro_z_dps=round(float(gz_raw), 4),
                pitch_deg=round(pitch, 3),
                roll_deg=round(roll, 3),
                station_m=None,
            )
        )
    return packets


def simulated_station_marks(
    *,
    speed_mps: float = 1.25,
    interval_s: float = 0.1,
    span_m: float = 20.0,
    mark_spacing_m: float = 2.0,
    sequence_start: int = 0,
) -> list[tuple[int, float]]:
    """Sequence numbers where an operator would record manual station marks (SIMULATED)."""
    marks: list[tuple[int, float]] = []
    station = 0.0
    while station <= span_m + 1e-9:
        t = station / speed_mps if speed_mps > 0 else 0.0
        seq = sequence_start + int(round(t / interval_s))
        marks.append((seq, float(round(station, 3))))
        station += mark_spacing_m
    return marks


def sample_biases() -> dict[str, float]:
    """Non-zero sensor biases used by the simulated sample surveys."""
    return {
        "tof_scale": 1.0,
        "tof_offset_m": 0.0,
        "ultrasonic_offset_m": -0.008,   # raw ultrasonic reads 8 mm farther than TOF
        "accel_bias_x_g": 0.015,
        "accel_bias_y_g": -0.010,
        "accel_bias_z_g": 0.020,
        "gyro_bias_x_dps": 0.30,
        "gyro_bias_y_dps": -0.20,
        "gyro_bias_z_dps": 0.10,
        "mounting_pitch_offset_deg": 0.0,
        "mounting_roll_offset_deg": 0.0,
        "sensor_separation_m": 0.060,
        "reference_temperature_c": 20.0,
        "complementary_alpha": 0.98,
        "tof_mounting": "Downward",
        "ultrasonic_mounting": "Downward",
    }


def packet_payload(packet: TelemetryPacket) -> dict[str, Any]:
    return packet.to_payload()
