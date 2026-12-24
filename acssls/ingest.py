"""Telemetry ingest: validation, duplicate/gap detection, raw storage, processing."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import config
from .calculations import Calibration
from .database import (
    Database,
    _insert_event,
    _insert_processed_conn,
    _insert_raw_conn,
    utc_now_iso,
)
from .processing import FusionState, flags_to_json, parse_flags, process_packet
from .telemetry import (
    TelemetryPacket,
    TelemetryValidationError,
    packet_to_json,
    parse_telemetry,
)


@dataclass
class IngestResult:
    status: str  # accepted | duplicate | rejected
    reason: str = ""
    raw_id: int | None = None
    processed_id: int | None = None
    flags: list[str] = field(default_factory=list)


def ingest_packet(
    db: Database,
    packet: TelemetryPacket,
    *,
    is_simulated: bool = False,
    received_at: str | None = None,
    source: str = "ingest",
    raw_json: str | None = None,
) -> IngestResult:
    """Store one validated packet: raw first, then processed, with quality flags.

    - Duplicate (survey_id, device_id, sequence) packets are rejected.
    - Sequence gaps and out-of-order packets are accepted but flagged and logged.
    - Raw telemetry is always preserved verbatim (JSON) before processing.
    """
    now = received_at or utc_now_iso()
    survey_id = packet.survey_id
    device_id = packet.device_id
    seq = int(packet.sequence)
    ts = int(packet.timestamp_ms)
    extra_flags: list[str] = []

    try:
        with db.connection() as conn:
            survey_row = conn.execute("SELECT * FROM surveys WHERE survey_id = ?", (survey_id,)).fetchone()
            if survey_row is None:
                _insert_event(
                    conn,
                    "unknown_survey",
                    f"Packet rejected: survey '{survey_id}' does not exist (device {device_id}, sequence {seq}).",
                    severity="warning",
                    source=source,
                    details={"device_id": device_id, "sequence": seq},
                )
                return IngestResult(status="rejected", reason=f"Unknown survey_id '{survey_id}'")

            dup = conn.execute(
                "SELECT id FROM raw_sensor_readings WHERE survey_id = ? AND device_id = ? AND sequence_no = ?",
                (survey_id, device_id, seq),
            ).fetchone()
            if dup is not None:
                _insert_event(
                    conn,
                    "duplicate_packet",
                    f"Duplicate packet ignored: survey '{survey_id}', device {device_id}, sequence {seq}.",
                    severity="warning",
                    source=source,
                    survey_id=survey_id,
                    details={"device_id": device_id, "sequence": seq, "existing_raw_id": int(dup["id"])},
                )
                return IngestResult(status="duplicate", reason="Duplicate sequence number", raw_id=int(dup["id"]))

            last_seq_row = conn.execute(
                "SELECT MAX(sequence_no) AS m, COUNT(*) AS c, MIN(timestamp_ms) AS min_ts FROM raw_sensor_readings WHERE survey_id = ? AND device_id = ?",
                (survey_id, device_id),
            ).fetchone()
            last_seq = int(last_seq_row["m"]) if last_seq_row is not None and last_seq_row["m"] is not None else None
            if last_seq is not None and last_seq_row["c"]:
                if seq > last_seq + 1:
                    missing = seq - last_seq - 1
                    extra_flags.append(config.FLAG_SEQUENCE_GAP)
                    _insert_event(
                        conn,
                        "sequence_gap",
                        f"Sequence gap detected for device {device_id}: {missing} packet(s) missing between {last_seq} and {seq}.",
                        severity="warning",
                        source=source,
                        survey_id=survey_id,
                        details={"device_id": device_id, "last_sequence": last_seq, "received_sequence": seq, "missing_count": missing},
                    )
                elif seq <= last_seq:
                    extra_flags.append(config.FLAG_OUT_OF_ORDER)
                    _insert_event(
                        conn,
                        "out_of_order_packet",
                        f"Out-of-order packet accepted: sequence {seq} arrived after {last_seq} (device {device_id}).",
                        severity="warning",
                        source=source,
                        survey_id=survey_id,
                        details={"device_id": device_id, "last_sequence": last_seq, "received_sequence": seq},
                    )

            last_proc = conn.execute(
                "SELECT * FROM processed_readings WHERE survey_id = ? ORDER BY timestamp_ms DESC, sequence_no DESC, id DESC LIMIT 1",
                (survey_id,),
            ).fetchone()
            if last_proc is not None and ts < int(last_proc["timestamp_ms"]):
                extra_flags.append(config.FLAG_NON_MONOTONIC)

            # Calibration assigned to this survey (fall back to active / factory default)
            cal_row = None
            if survey_row["calibration_id"] is not None:
                cal_row = conn.execute("SELECT * FROM calibration_records WHERE id = ?", (survey_row["calibration_id"],)).fetchone()
            if cal_row is None:
                cal_row = conn.execute("SELECT * FROM calibration_records WHERE is_active = 1 ORDER BY id DESC LIMIT 1").fetchone()
            if cal_row is None:
                cal_row = conn.execute("SELECT * FROM calibration_records ORDER BY id ASC LIMIT 1").fetchone()
            calibration = Calibration.from_row(dict(cal_row)) if cal_row is not None else Calibration()

            min_ts = last_seq_row["min_ts"] if last_seq_row is not None else None
            first_ts = min(int(min_ts), ts) if min_ts is not None else ts

            state = FusionState()
            if last_proc is not None and last_proc["pitch_deg"] is not None and last_proc["roll_deg"] is not None:
                state = FusionState(
                    prev_pitch_deg=float(last_proc["pitch_deg"]),
                    prev_roll_deg=float(last_proc["roll_deg"]),
                    prev_timestamp_ms=int(last_proc["timestamp_ms"]),
                )

            processed, _ = process_packet(
                packet,
                calibration,
                state,
                first_timestamp_ms=first_ts,
                is_simulated=is_simulated,
                processed_at=now,
            )
            processed["flags"] = list(dict.fromkeys(list(processed["flags"]) + extra_flags))

            raw_data: dict[str, Any] = {
                "survey_id": survey_id,
                "device_id": device_id,
                "sequence_no": seq,
                "timestamp_ms": ts,
                "received_at": now,
                "tof_distance_mm": packet.tof_distance_mm,
                "tof_status": packet.tof_status,
                "ultrasonic_distance_cm": packet.ultrasonic_distance_cm,
                "ultrasonic_echo_time_us": packet.ultrasonic_echo_time_us,
                "ultrasonic_status": packet.ultrasonic_status,
                "accel_x_g": packet.accel_x_g,
                "accel_y_g": packet.accel_y_g,
                "accel_z_g": packet.accel_z_g,
                "gyro_x_dps": packet.gyro_x_dps,
                "gyro_y_dps": packet.gyro_y_dps,
                "gyro_z_dps": packet.gyro_z_dps,
                "firmware_pitch_deg": packet.pitch_deg,
                "firmware_roll_deg": packet.roll_deg,
                "station_m": packet.station_m,
                "raw_json": raw_json if raw_json is not None else packet_to_json(packet),
                "is_simulated": 1 if is_simulated else 0,
            }
            try:
                raw_id = _insert_raw_conn(conn, raw_data)
            except sqlite3.IntegrityError:
                return IngestResult(status="duplicate", reason="Duplicate sequence number (concurrent insert)")

            processed["raw_id"] = raw_id
            processed["quality_flags"] = flags_to_json(processed["flags"])
            processed_id = _insert_processed_conn(conn, processed)
            conn.execute("UPDATE surveys SET updated_at = ? WHERE survey_id = ?", (now, survey_id))

            db._refresh_outliers_conn(conn, survey_id)
            final_row = conn.execute("SELECT quality_flags FROM processed_readings WHERE id = ?", (processed_id,)).fetchone()
            final_flags = parse_flags(final_row["quality_flags"]) if final_row is not None else processed["flags"]
            return IngestResult(status="accepted", raw_id=raw_id, processed_id=processed_id, flags=final_flags)
    except sqlite3.OperationalError as exc:
        return IngestResult(status="rejected", reason=f"Database error: {exc}")


def ingest_payload(
    db: Database,
    payload: bytes | str | dict[str, Any],
    *,
    is_simulated: bool = False,
    source: str = "mqtt",
    received_at: str | None = None,
) -> IngestResult:
    """Validate a raw JSON payload then ingest it. Malformed packets are rejected and logged."""
    try:
        packet = parse_telemetry(payload)
    except TelemetryValidationError as exc:
        db.log_event(
            "telemetry_rejected",
            f"Malformed telemetry rejected ({len(exc.errors)} error(s)): {exc.errors[0]}",
            severity="warning",
            source=source,
            details={"errors": exc.errors},
        )
        return IngestResult(status="rejected", reason="; ".join(exc.errors))
    if isinstance(payload, (bytes, bytearray)):
        raw_text = bytes(payload).decode("utf-8")
    elif isinstance(payload, str):
        raw_text = payload
    elif isinstance(payload, Mapping):
        raw_text = json.dumps(payload, separators=(",", ":"))
    else:
        raw_text = None
    return ingest_packet(
        db,
        packet,
        is_simulated=is_simulated,
        received_at=received_at,
        source=source,
        raw_json=raw_text,
    )
