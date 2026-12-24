"""MQTT telemetry JSON contract: parsing, validation and serialisation.

Topic: acssls/v1/rover/telemetry  (QoS 1, ESP32 -> Raspberry Pi)

Packet shape (version 1):
{
  "schema_version": 1,
  "survey_id": "ACSSLS_001",
  "device_id": "ROVER_01",
  "sequence": 105,
  "timestamp_ms": 1786800000000,
  "tof400f":   {"distance_mm": 850, "status": "valid"},
  "ultrasonic":{"distance_cm": 85.8, "echo_time_us": 5000, "status": "valid"},
  "mpu6050": {
      "accel_x_g": 0.02, "accel_y_g": 0.01, "accel_z_g": 1.00,
      "gyro_x_dps": 0.5, "gyro_y_dps": 0.2, "gyro_z_dps": 0.1,
      "pitch_deg": 2.5, "roll_deg": 0.8
  },
  "station_m": null
}

Raw packets are preserved verbatim in raw_sensor_readings.raw_json.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from typing import Any, Mapping

SCHEMA_VERSION = 1
VALID_STATUSES = {"valid", "invalid", "timeout", "out_of_range", "error", "stale"}


class TelemetryValidationError(ValueError):
    """Raised when a telemetry packet is malformed and must be rejected."""

    def __init__(self, errors: list[str], raw: Any = None):
        self.errors = list(errors)
        self.raw = raw
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class TelemetryPacket:
    survey_id: str
    device_id: str
    sequence: int
    timestamp_ms: int
    tof_distance_mm: float | None
    tof_status: str
    ultrasonic_distance_cm: float | None
    ultrasonic_echo_time_us: float | None
    ultrasonic_status: str
    accel_x_g: float
    accel_y_g: float
    accel_z_g: float
    gyro_x_dps: float
    gyro_y_dps: float
    gyro_z_dps: float
    pitch_deg: float | None = None
    roll_deg: float | None = None
    station_m: float | None = None
    schema_version: int = SCHEMA_VERSION

    def to_payload(self) -> dict[str, Any]:
        """Serialise back to the nested MQTT JSON contract."""
        return {
            "schema_version": self.schema_version,
            "survey_id": self.survey_id,
            "device_id": self.device_id,
            "sequence": self.sequence,
            "timestamp_ms": self.timestamp_ms,
            "tof400f": {"distance_mm": self.tof_distance_mm, "status": self.tof_status},
            "ultrasonic": {
                "distance_cm": self.ultrasonic_distance_cm,
                "echo_time_us": self.ultrasonic_echo_time_us,
                "status": self.ultrasonic_status,
            },
            "mpu6050": {
                "accel_x_g": self.accel_x_g,
                "accel_y_g": self.accel_y_g,
                "accel_z_g": self.accel_z_g,
                "gyro_x_dps": self.gyro_x_dps,
                "gyro_y_dps": self.gyro_y_dps,
                "gyro_z_dps": self.gyro_z_dps,
                "pitch_deg": self.pitch_deg,
                "roll_deg": self.roll_deg,
            },
            "station_m": self.station_m,
        }

    @classmethod
    def from_raw_row(cls, row: Mapping[str, Any]) -> "TelemetryPacket":
        d = dict(row)
        return cls(
            survey_id=str(d["survey_id"]),
            device_id=str(d["device_id"]),
            sequence=int(d["sequence_no"] if "sequence_no" in d else d["sequence"]),
            timestamp_ms=int(d["timestamp_ms"]),
            tof_distance_mm=_opt_float(d.get("tof_distance_mm")),
            tof_status=str(d.get("tof_status") or ""),
            ultrasonic_distance_cm=_opt_float(d.get("ultrasonic_distance_cm")),
            ultrasonic_echo_time_us=_opt_float(d.get("ultrasonic_echo_time_us")),
            ultrasonic_status=str(d.get("ultrasonic_status") or ""),
            accel_x_g=float(d["accel_x_g"]),
            accel_y_g=float(d["accel_y_g"]),
            accel_z_g=float(d["accel_z_g"]),
            gyro_x_dps=float(d["gyro_x_dps"]),
            gyro_y_dps=float(d["gyro_y_dps"]),
            gyro_z_dps=float(d["gyro_z_dps"]),
            pitch_deg=_opt_float(d.get("firmware_pitch_deg")),
            roll_deg=_opt_float(d.get("firmware_roll_deg")),
            station_m=_opt_float(d.get("station_m")),
        )


def _opt_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _number(
    mapping: Mapping[str, Any], key: str, path: str, errors: list[str], *, optional: bool = False
) -> float | None:
    if key not in mapping or mapping[key] is None:
        if not optional:
            errors.append(f"{path}.{key} is required")
        return None
    value = mapping[key]
    if not _is_number(value):
        errors.append(f"{path}.{key} must be a finite number")
        return None
    return float(value)


def _mapping(payload: Mapping[str, Any], key: str, errors: list[str]) -> Mapping[str, Any]:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        errors.append(f"{key} must be an object")
        return {}
    return value


def _status(mapping: Mapping[str, Any], path: str, errors: list[str]) -> str:
    value = mapping.get("status")
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{path}.status is required and must be a string")
        return ""
    status = value.strip().lower()
    if status not in VALID_STATUSES:
        errors.append(f"{path}.status '{value}' is not a recognised status ({sorted(VALID_STATUSES)})")
    return status


def parse_telemetry(payload: bytes | bytearray | str | Mapping[str, Any]) -> TelemetryPacket:
    """Parse and validate a telemetry payload. Raises TelemetryValidationError."""
    errors: list[str] = []
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise TelemetryValidationError([f"payload is not valid UTF-8: {exc}"]) from exc
    if isinstance(payload, str):
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise TelemetryValidationError([f"payload is not valid JSON: {exc.msg} at char {exc.pos}"], payload) from exc
    else:
        data = payload

    if not isinstance(data, Mapping):
        raise TelemetryValidationError(["payload must be a JSON object"])

    schema_version = data.get("schema_version", SCHEMA_VERSION)
    if not isinstance(schema_version, int) or isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")

    survey_id = data.get("survey_id")
    if not isinstance(survey_id, str) or not survey_id.strip():
        errors.append("survey_id is required and must be a non-empty string")
        survey_id = ""
    device_id = data.get("device_id")
    if not isinstance(device_id, str) or not device_id.strip():
        errors.append("device_id is required and must be a non-empty string")
        device_id = ""

    sequence = data.get("sequence")
    if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
        errors.append("sequence is required and must be a non-negative integer")
        sequence = 0

    timestamp_ms = data.get("timestamp_ms")
    if not _is_number(timestamp_ms) or float(timestamp_ms) < 0 or float(timestamp_ms) != int(timestamp_ms):
        errors.append("timestamp_ms is required and must be a non-negative integer")
        timestamp_ms = 0
    timestamp_ms = int(timestamp_ms)

    tof = _mapping(data, "tof400f", errors)
    ultrasonic = _mapping(data, "ultrasonic", errors)
    mpu = _mapping(data, "mpu6050", errors)

    tof_distance = _number(tof, "distance_mm", "tof400f", errors, optional=True)
    tof_status = _status(tof, "tof400f", errors) if tof else ""

    u_distance_cm = _number(ultrasonic, "distance_cm", "ultrasonic", errors, optional=True)
    u_echo_us = _number(ultrasonic, "echo_time_us", "ultrasonic", errors, optional=True)
    u_status = _status(ultrasonic, "ultrasonic", errors) if ultrasonic else ""

    ax = _number(mpu, "accel_x_g", "mpu6050", errors)
    ay = _number(mpu, "accel_y_g", "mpu6050", errors)
    az = _number(mpu, "accel_z_g", "mpu6050", errors)
    gx = _number(mpu, "gyro_x_dps", "mpu6050", errors)
    gy = _number(mpu, "gyro_y_dps", "mpu6050", errors)
    gz = _number(mpu, "gyro_z_dps", "mpu6050", errors)
    firmware_pitch = _number(mpu, "pitch_deg", "mpu6050", errors, optional=True)
    firmware_roll = _number(mpu, "roll_deg", "mpu6050", errors, optional=True)

    station_m = _number(data, "station_m", "packet", errors, optional=True)

    if errors:
        raise TelemetryValidationError(errors, data)

    assert ax is not None and ay is not None and az is not None
    assert gx is not None and gy is not None and gz is not None
    return TelemetryPacket(
        survey_id=survey_id.strip(),
        device_id=device_id.strip(),
        sequence=sequence,
        timestamp_ms=timestamp_ms,
        tof_distance_mm=tof_distance,
        tof_status=tof_status,
        ultrasonic_distance_cm=u_distance_cm,
        ultrasonic_echo_time_us=u_echo_us,
        ultrasonic_status=u_status,
        accel_x_g=ax,
        accel_y_g=ay,
        accel_z_g=az,
        gyro_x_dps=gx,
        gyro_y_dps=gy,
        gyro_z_dps=gz,
        pitch_deg=firmware_pitch,
        roll_deg=firmware_roll,
        station_m=station_m,
        schema_version=SCHEMA_VERSION,
    )


def packet_to_json(packet: TelemetryPacket) -> str:
    return json.dumps(packet.to_payload(), separators=(",", ":"))
