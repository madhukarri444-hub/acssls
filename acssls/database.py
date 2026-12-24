"""SQLite persistence layer for ACSSLS.

Tables: surveys, raw_sensor_readings, processed_readings, calibration_records,
station_marks, system_events. Raw readings are preserved permanently; processed
readings are separate rows tagged with the calibration version that produced them.
"""
from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import numpy as np
import pandas as pd

from . import config
from .calculations import Calibration, assign_manual_stations
from .processing import (
    FusionState,
    compute_outlier_mask,
    flags_to_json,
    parse_flags,
    process_packet,
)
from .telemetry import TelemetryPacket

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

RAW_COLUMNS = [
    "survey_id",
    "device_id",
    "sequence_no",
    "timestamp_ms",
    "received_at",
    "tof_distance_mm",
    "tof_status",
    "ultrasonic_distance_cm",
    "ultrasonic_echo_time_us",
    "ultrasonic_status",
    "accel_x_g",
    "accel_y_g",
    "accel_z_g",
    "gyro_x_dps",
    "gyro_y_dps",
    "gyro_z_dps",
    "firmware_pitch_deg",
    "firmware_roll_deg",
    "station_m",
    "raw_json",
    "is_simulated",
]

PROCESSED_COLUMNS = [
    "raw_id",
    "survey_id",
    "device_id",
    "sequence_no",
    "timestamp_ms",
    "time_s",
    "station_m",
    "tof_corrected_m",
    "ultrasonic_raw_m",
    "ultrasonic_corrected_m",
    "tilt_tof_m",
    "tilt_ultrasonic_m",
    "sensor_diff_m",
    "sensor_abs_diff_m",
    "sensor_pct_diff",
    "pitch_deg",
    "roll_deg",
    "pitch_acc_deg",
    "roll_acc_deg",
    "accel_x_g",
    "accel_y_g",
    "accel_z_g",
    "gyro_x_dps",
    "gyro_y_dps",
    "gyro_z_dps",
    "accel_magnitude_g",
    "is_valid",
    "is_outlier",
    "quality_flags",
    "calibration_id",
    "processed_at",
    "is_simulated",
]

SURVEY_COLUMNS = [
    "survey_id",
    "location",
    "operator_id",
    "notes",
    "span_length_m",
    "start_station_m",
    "end_station_m",
    "target_sampling_interval_s",
    "reference_sensor_height_m",
    "tof_mounting",
    "ultrasonic_mounting",
    "reference_temperature_c",
    "calibration_id",
    "status",
    "is_simulated",
    "created_at",
    "updated_at",
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _insert_event(
    conn: sqlite3.Connection,
    event_type: str,
    message: str,
    *,
    severity: str = "info",
    source: str = "app",
    survey_id: str | None = None,
    details: Any = None,
    timestamp: str | None = None,
) -> int:
    if details is not None and not isinstance(details, str):
        details = json.dumps(details, default=str)
    cur = conn.execute(
        "INSERT INTO system_events (timestamp, event_type, severity, source, survey_id, message, details) VALUES (?,?,?,?,?,?,?)",
        (timestamp or utc_now_iso(), event_type, severity, source, survey_id, message, details),
    )
    return int(cur.lastrowid)


def _insert_raw_conn(conn: sqlite3.Connection, data: Mapping[str, Any]) -> int:
    cols = [c for c in RAW_COLUMNS if c in data]
    placeholders = ",".join("?" for _ in cols)
    values = [data[c] for c in cols]
    cur = conn.execute(f"INSERT INTO raw_sensor_readings ({','.join(cols)}) VALUES ({placeholders})", values)
    return int(cur.lastrowid)


def _insert_processed_conn(conn: sqlite3.Connection, data: Mapping[str, Any]) -> int:
    cols = [c for c in PROCESSED_COLUMNS if c in data]
    placeholders = ",".join("?" for _ in cols)
    values = [data[c] for c in cols]
    cur = conn.execute(f"INSERT INTO processed_readings ({','.join(cols)}) VALUES ({placeholders})", values)
    return int(cur.lastrowid)


def _calibration_from_row(row: Mapping[str, Any] | None) -> Calibration | None:
    if row is None:
        return None
    return Calibration.from_row(row)


class Database:
    """Thin SQLite repository. Every method opens its own short-lived connection
    so it is safe to call from Streamlit request threads and the MQTT thread."""

    def __init__(self, path: str | Path | None = None, *, auto_init: bool = True):
        self.path = Path(path) if path is not None else config.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if auto_init:
            self.init()

    # ------------------------------------------------------------------ setup
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self) -> None:
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        with self.connection() as conn:
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
            except sqlite3.OperationalError:
                pass
            conn.executescript(schema)
            count = conn.execute("SELECT COUNT(*) FROM calibration_records").fetchone()[0]
            if count == 0:
                default = Calibration()
                d = default.to_dict()
                d["name"] = "Factory default (uncalibrated)"
                d["notes"] = (
                    "Uncalibrated initial state: aT = 1, bT = 0, zero offsets and biases. "
                    "Create a field calibration record before claiming traceable accuracy."
                )
                d["created_at"] = utc_now_iso()
                d["is_active"] = 1
                cols = ["name", "created_at", "is_active"] + Calibration.field_names()[1:]
                cols = [c for c in cols if c in d]
                conn.execute(
                    f"INSERT INTO calibration_records ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                    [d[c] for c in cols],
                )
                _insert_event(conn, "database_initialized", "Database initialised with factory-default calibration.", severity="info", source="database")

    # ------------------------------------------------------------------ events
    def log_event(
        self,
        event_type: str,
        message: str,
        *,
        severity: str = "info",
        source: str = "app",
        survey_id: str | None = None,
        details: Any = None,
    ) -> int:
        with self.connection() as conn:
            return _insert_event(conn, event_type, message, severity=severity, source=source, survey_id=survey_id, details=details)

    def list_events(
        self,
        limit: int = 50,
        *,
        survey_id: str | None = None,
        severity: str | None = None,
        event_type: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM system_events"
        clauses: list[str] = []
        params: list[Any] = []
        if survey_id:
            clauses.append("survey_id = ?")
            params.append(survey_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ calibration
    def create_calibration(self, data: Mapping[str, Any] | Calibration, *, activate: bool = False, source: str = "app") -> int:
        if isinstance(data, Calibration):
            payload = data.to_dict()
        else:
            payload = dict(data)
            supplied_name = str(payload.get("name") or "").strip()
            base = Calibration().to_dict()
            base.update(payload)
            payload = base
            payload["name"] = supplied_name
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("Calibration name is required.")
        alpha = float(payload.get("complementary_alpha", config.DEFAULT_COMPLEMENTARY_ALPHA))
        if not (0.0 <= alpha <= 1.0):
            raise ValueError("Complementary filter alpha must be between 0 and 1.")
        try:
            scale = float(payload.get("tof_scale", 1.0))
        except (TypeError, ValueError) as exc:
            raise ValueError("TOF scale factor must be numeric.") from exc
        if not math.isfinite(scale) or abs(scale) < 1e-9:
            raise ValueError("TOF scale factor must be a finite non-zero number.")
        temp = float(payload.get("reference_temperature_c", config.DEFAULT_TEMPERATURE_C))
        if not math.isfinite(temp) or temp < -40 or temp > 80:
            raise ValueError("Reference temperature must be a realistic air temperature in degrees Celsius.")
        for key in Calibration.field_names()[1:]:
            value = payload.get(key)
            if key == "notes":
                payload[key] = str(value or "")
                continue
            if key in {"tof_mounting", "ultrasonic_mounting"}:
                payload[key] = str(value or "Downward")
                continue
            try:
                f = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Calibration field '{key}' must be numeric.") from exc
            if not math.isfinite(f):
                raise ValueError(f"Calibration field '{key}' must be finite.")
            payload[key] = f
        payload["name"] = name
        payload["created_at"] = utc_now_iso()
        payload["is_active"] = 1 if activate else 0
        cols = ["name", "created_at", "is_active"] + Calibration.field_names()[1:]
        cols = [c for c in cols if c in payload]
        with self.connection() as conn:
            if activate:
                conn.execute("UPDATE calibration_records SET is_active = 0")
            cur = conn.execute(
                f"INSERT INTO calibration_records ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                [payload[c] for c in cols],
            )
            new_id = int(cur.lastrowid)
            _insert_event(
                conn,
                "calibration_created",
                f"Calibration record '{name}' created (id {new_id})" + (" and activated." if activate else "."),
                source=source,
                details={"calibration_id": new_id, "active": bool(activate)},
            )
        return new_id

    def get_calibration(self, calibration_id: int | None) -> Calibration | None:
        if calibration_id is None:
            return None
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM calibration_records WHERE id = ?", (int(calibration_id),)).fetchone()
        return _calibration_from_row(row)

    def get_active_calibration(self) -> Calibration:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM calibration_records WHERE is_active = 1 ORDER BY id DESC LIMIT 1").fetchone()
            if row is None:
                row = conn.execute("SELECT * FROM calibration_records ORDER BY id ASC LIMIT 1").fetchone()
        cal = _calibration_from_row(row)
        return cal if cal is not None else Calibration()

    def list_calibrations(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM calibration_records ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def activate_calibration(self, calibration_id: int, source: str = "app") -> None:
        with self.connection() as conn:
            row = conn.execute("SELECT id, name FROM calibration_records WHERE id = ?", (int(calibration_id),)).fetchone()
            if row is None:
                raise ValueError(f"Calibration record {calibration_id} does not exist.")
            conn.execute("UPDATE calibration_records SET is_active = 0")
            conn.execute("UPDATE calibration_records SET is_active = 1 WHERE id = ?", (int(calibration_id),))
            _insert_event(conn, "calibration_activated", f"Calibration '{row['name']}' (id {calibration_id}) activated.", source=source)

    # ---------------------------------------------------------------- surveys
    def create_survey(self, data: Mapping[str, Any]) -> str:
        d = dict(data)
        survey_id = str(d.get("survey_id") or "").strip()
        if not survey_id:
            raise ValueError("Survey ID is required.")
        try:
            span = float(d.get("span_length_m", config.NOMINAL_SPAN_M))
            start = float(d.get("start_station_m", 0.0))
            end = float(d.get("end_station_m", span))
            interval = float(d.get("target_sampling_interval_s", config.DEFAULT_SAMPLING_INTERVAL_S))
        except (TypeError, ValueError) as exc:
            raise ValueError("Span, station and sampling interval inputs must be numeric.") from exc
        if not all(math.isfinite(v) for v in (span, start, end, interval)):
            raise ValueError("Survey numeric inputs must be finite.")
        if span <= 0:
            raise ValueError("Nominal span length must be greater than zero.")
        if end <= start:
            raise ValueError("Ending station must be greater than starting station.")
        if interval <= 0:
            raise ValueError("Target sampling interval must be greater than zero.")
        ref_height = d.get("reference_sensor_height_m")
        if ref_height in ("", None):
            ref_height = None
        else:
            try:
                ref_height = float(ref_height)
            except (TypeError, ValueError) as exc:
                raise ValueError("Reference sensor height must be numeric or blank.") from exc
            if not math.isfinite(ref_height) or ref_height <= 0:
                raise ValueError("Reference sensor height must be a positive number when provided.")

        calib_id = d.get("calibration_id")
        if calib_id in ("", None):
            calib = self.get_active_calibration()
            calib_id = calib.id
        else:
            calib_id = int(calib_id)
            if self.get_calibration(calib_id) is None:
                raise ValueError("Selected calibration record does not exist.")
        temp = d.get("reference_temperature_c", config.DEFAULT_TEMPERATURE_C)
        try:
            temp = float(temp)
        except (TypeError, ValueError) as exc:
            raise ValueError("Reference temperature must be numeric.") from exc
        if not math.isfinite(temp) or temp < -40 or temp > 80:
            raise ValueError("Reference temperature must be between -40 and 80 degrees Celsius.")

        now = utc_now_iso()
        payload = {
            "survey_id": survey_id,
            "location": str(d.get("location") or "").strip(),
            "operator_id": str(d.get("operator_id") or "").strip(),
            "notes": str(d.get("notes") or "").strip(),
            "span_length_m": span,
            "start_station_m": start,
            "end_station_m": end,
            "target_sampling_interval_s": interval,
            "reference_sensor_height_m": ref_height,
            "tof_mounting": str(d.get("tof_mounting") or "Downward"),
            "ultrasonic_mounting": str(d.get("ultrasonic_mounting") or "Downward"),
            "reference_temperature_c": temp,
            "calibration_id": calib_id,
            "status": "planned",
            "is_simulated": 1 if d.get("is_simulated") else 0,
            "created_at": now,
            "updated_at": now,
        }
        with self.connection() as conn:
            exists = conn.execute("SELECT 1 FROM surveys WHERE survey_id = ?", (survey_id,)).fetchone()
            if exists:
                raise ValueError(f"Survey ID '{survey_id}' already exists.")
            conn.execute(
                f"INSERT INTO surveys ({','.join(SURVEY_COLUMNS)}) VALUES ({','.join('?' for _ in SURVEY_COLUMNS)})",
                [payload[c] for c in SURVEY_COLUMNS],
            )
            _insert_event(
                conn,
                "survey_created",
                f"Survey '{survey_id}' created at '{payload['location'] or 'unspecified location'}'."
                + (" [SIMULATED]" if payload["is_simulated"] else ""),
                survey_id=survey_id,
                details={"span_length_m": span, "sampling_interval_s": interval, "calibration_id": calib_id},
            )
        return survey_id

    def get_survey(self, survey_id: str | None) -> dict[str, Any] | None:
        if not survey_id:
            return None
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM surveys WHERE survey_id = ?", (survey_id,)).fetchone()
        return dict(row) if row is not None else None

    def list_surveys(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM raw_sensor_readings r WHERE r.survey_id = s.survey_id) AS reading_count,
                       (SELECT COUNT(*) FROM processed_readings p WHERE p.survey_id = s.survey_id) AS processed_count
                FROM surveys s
                ORDER BY s.id DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def default_survey_id(self) -> str | None:
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT survey_id FROM surveys
                ORDER BY CASE WHEN status IN ('running','paused') THEN 0 ELSE 1 END, id DESC
                LIMIT 1
                """
            ).fetchone()
        return row["survey_id"] if row is not None else None

    def set_survey_status(self, survey_id: str, new_status: str, *, source: str = "app") -> str:
        if new_status not in config.SURVEY_STATUSES:
            raise ValueError(f"Unknown survey status '{new_status}'.")
        now = utc_now_iso()
        with self.connection() as conn:
            row = conn.execute("SELECT status, started_at FROM surveys WHERE survey_id = ?", (survey_id,)).fetchone()
            if row is None:
                raise ValueError(f"Survey '{survey_id}' does not exist.")
            old_status = row["status"]
            if new_status == old_status:
                return old_status
            if new_status not in config.SURVEY_TRANSITIONS.get(old_status, set()):
                raise ValueError(f"Cannot change survey status from '{old_status}' to '{new_status}'.")
            started_at = row["started_at"]
            ended_at_sql = "ended_at = ?" if new_status == "completed" else "ended_at = ended_at"
            params: list[Any] = [new_status, now]
            if new_status == "running" and not started_at:
                params.append(now)
                started_sql = "started_at = ?"
            else:
                started_sql = "started_at = started_at"
            sql = f"UPDATE surveys SET status = ?, updated_at = ?, {started_sql}, {ended_at_sql} WHERE survey_id = ?"
            if new_status == "completed":
                params.append(now)
            params.append(survey_id)
            conn.execute(sql, params)
            _insert_event(
                conn,
                "survey_status_changed",
                f"Survey '{survey_id}' status changed: {old_status} -> {new_status}.",
                source=source,
                survey_id=survey_id,
                details={"from": old_status, "to": new_status},
            )
        return new_status

    # ------------------------------------------------------------------- raw
    def raw_exists(self, survey_id: str, device_id: str, sequence_no: int) -> bool:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM raw_sensor_readings WHERE survey_id = ? AND device_id = ? AND sequence_no = ?",
                (survey_id, device_id, int(sequence_no)),
            ).fetchone()
        return row is not None

    def max_sequence(self, survey_id: str, device_id: str | None = None) -> int | None:
        with self.connection() as conn:
            if device_id:
                row = conn.execute(
                    "SELECT MAX(sequence_no) AS m FROM raw_sensor_readings WHERE survey_id = ? AND device_id = ?",
                    (survey_id, device_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT MAX(sequence_no) AS m FROM raw_sensor_readings WHERE survey_id = ?", (survey_id,)
                ).fetchone()
        return int(row["m"]) if row is not None and row["m"] is not None else None

    def min_timestamp(self, survey_id: str) -> int | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT MIN(timestamp_ms) AS m FROM raw_sensor_readings WHERE survey_id = ?", (survey_id,)
            ).fetchone()
        return int(row["m"]) if row is not None and row["m"] is not None else None

    def count_raw(self, survey_id: str) -> int:
        with self.connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM raw_sensor_readings WHERE survey_id = ?", (survey_id,)).fetchone()
        return int(row["c"]) if row is not None else 0

    def insert_raw(self, data: Mapping[str, Any]) -> int:
        with self.connection() as conn:
            return _insert_raw_conn(conn, data)

    def get_latest_raw(self, survey_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM raw_sensor_readings WHERE survey_id = ? ORDER BY timestamp_ms DESC, sequence_no DESC, id DESC LIMIT 1",
                (survey_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def fetch_raw_df(self, survey_id: str) -> pd.DataFrame:
        with self.connection() as conn:
            df = pd.read_sql_query(
                "SELECT * FROM raw_sensor_readings WHERE survey_id = ? ORDER BY timestamp_ms, sequence_no, id",
                conn,
                params=(survey_id,),
            )
        return df

    # ------------------------------------------------------------- processed
    def insert_processed(self, data: Mapping[str, Any]) -> int:
        with self.connection() as conn:
            return _insert_processed_conn(conn, data)

    def get_last_processed(self, survey_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM processed_readings WHERE survey_id = ? ORDER BY timestamp_ms DESC, sequence_no DESC, id DESC LIMIT 1",
                (survey_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def get_latest_processed(self, survey_id: str) -> dict[str, Any] | None:
        return self.get_last_processed(survey_id)

    def fetch_processed_df(self, survey_id: str) -> pd.DataFrame:
        with self.connection() as conn:
            df = pd.read_sql_query(
                "SELECT * FROM processed_readings WHERE survey_id = ? ORDER BY timestamp_ms, sequence_no, id",
                conn,
                params=(survey_id,),
            )
        if len(df) == 0:
            df["manual_station_m"] = pd.Series(dtype=float)
            df["station_source"] = pd.Series(dtype=str)
            return df
        marks = self.station_marks_pairs(survey_id)
        manual = assign_manual_stations(df["sequence_no"], marks)
        packet_station = pd.to_numeric(df["station_m"], errors="coerce")
        effective = packet_station.where(packet_station.notna(), manual)
        df["manual_station_m"] = manual
        df["station_m"] = effective
        df["station_source"] = np.where(packet_station.notna(), "telemetry", np.where(manual.notna(), "manual mark", ""))
        return df

    def _refresh_outliers_conn(self, conn: sqlite3.Connection, survey_id: str) -> int:
        rows = conn.execute(
            "SELECT id, tilt_tof_m, tilt_ultrasonic_m, quality_flags, is_outlier FROM processed_readings WHERE survey_id = ? ORDER BY timestamp_ms, sequence_no, id",
            (survey_id,),
        ).fetchall()
        if len(rows) == 0:
            return 0
        df = pd.DataFrame([dict(r) for r in rows])
        mask = compute_outlier_mask(df).to_numpy(dtype=bool)
        flagged = 0
        for row, is_out in zip(rows, mask):
            flags = parse_flags(row["quality_flags"])
            new_flags = [f for f in flags if f != config.FLAG_OUTLIER]
            if bool(is_out):
                new_flags.append(config.FLAG_OUTLIER)
                flagged += 1
            new_json = flags_to_json(new_flags)
            new_is_outlier = 1 if bool(is_out) else 0
            if new_json != (row["quality_flags"] or "[]") or new_is_outlier != int(row["is_outlier"] or 0):
                conn.execute(
                    "UPDATE processed_readings SET quality_flags = ?, is_outlier = ? WHERE id = ?",
                    (new_json, new_is_outlier, row["id"]),
                )
        return flagged

    def refresh_outliers(self, survey_id: str) -> int:
        with self.connection() as conn:
            return self._refresh_outliers_conn(conn, survey_id)

    def reprocess_survey(self, survey_id: str, calibration_id: int | None = None, *, source: str = "app") -> int:
        """Recompute processed readings from preserved raw rows with a chosen calibration."""
        now = utc_now_iso()
        with self.connection() as conn:
            survey = conn.execute("SELECT * FROM surveys WHERE survey_id = ?", (survey_id,)).fetchone()
            if survey is None:
                raise ValueError(f"Survey '{survey_id}' does not exist.")
            use_cal_id = calibration_id if calibration_id is not None else survey["calibration_id"]
            cal_row = conn.execute("SELECT * FROM calibration_records WHERE id = ?", (int(use_cal_id),)).fetchone() if use_cal_id is not None else None
            if cal_row is None:
                cal_row = conn.execute("SELECT * FROM calibration_records WHERE is_active = 1 ORDER BY id DESC LIMIT 1").fetchone()
            if cal_row is None:
                cal_row = conn.execute("SELECT * FROM calibration_records ORDER BY id ASC LIMIT 1").fetchone()
            calib = _calibration_from_row(cal_row) or Calibration()
            raw_rows = conn.execute(
                "SELECT * FROM raw_sensor_readings WHERE survey_id = ? ORDER BY timestamp_ms, sequence_no, id",
                (survey_id,),
            ).fetchall()
            if len(raw_rows) == 0:
                conn.execute("UPDATE surveys SET calibration_id = ?, updated_at = ? WHERE survey_id = ?", (calib.id, now, survey_id))
                return 0
            conn.execute("DELETE FROM processed_readings WHERE survey_id = ?", (survey_id,))
            first_ts = min(int(r["timestamp_ms"]) for r in raw_rows)
            state = FusionState()
            count = 0
            for raw in raw_rows:
                packet = TelemetryPacket.from_raw_row(dict(raw))
                processed, state = process_packet(
                    packet,
                    calib,
                    state,
                    first_timestamp_ms=first_ts,
                    is_simulated=bool(raw["is_simulated"]),
                    processed_at=now,
                )
                processed["raw_id"] = int(raw["id"])
                processed["quality_flags"] = flags_to_json(processed["flags"])
                _insert_processed_conn(conn, processed)
                count += 1
            conn.execute(
                "UPDATE surveys SET calibration_id = ?, updated_at = ? WHERE survey_id = ?",
                (calib.id, now, survey_id),
            )
            outliers = self._refresh_outliers_conn(conn, survey_id)
            _insert_event(
                conn,
                "survey_reprocessed",
                f"Survey '{survey_id}' reprocessed from raw readings with calibration '{calib.name}' (id {calib.id}); {count} readings, {outliers} outliers flagged.",
                source=source,
                survey_id=survey_id,
                details={"calibration_id": calib.id, "readings": count, "outliers": outliers},
            )
        return count

    # ----------------------------------------------------------- station marks
    def add_station_mark(
        self,
        survey_id: str,
        sequence_no: int,
        station_m: float,
        note: str = "",
        *,
        is_simulated: bool = False,
        source: str = "operator",
    ) -> int:
        if self.get_survey(survey_id) is None:
            raise ValueError(f"Survey '{survey_id}' does not exist.")
        try:
            seq = int(sequence_no)
            station = float(station_m)
        except (TypeError, ValueError) as exc:
            raise ValueError("Sequence number and station must be numeric.") from exc
        if seq < 0:
            raise ValueError("Sequence number must be non-negative.")
        if not math.isfinite(station):
            raise ValueError("Station value must be finite.")
        now = utc_now_iso()
        try:
            with self.connection() as conn:
                cur = conn.execute(
                    "INSERT INTO station_marks (survey_id, sequence_no, station_m, note, is_simulated, recorded_at) VALUES (?,?,?,?,?,?)",
                    (survey_id, seq, station, str(note or ""), 1 if is_simulated else 0, now),
                )
                mark_id = int(cur.lastrowid)
                _insert_event(
                    conn,
                    "station_mark_added",
                    f"Manual station mark added: sequence {seq} -> {station:.3f} m (operator-measured, not an automatic sensor position).",
                    source=source,
                    survey_id=survey_id,
                    details={"mark_id": mark_id, "sequence_no": seq, "station_m": station, "is_simulated": bool(is_simulated)},
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"A station mark already exists for sequence {seq}.") from exc
        return mark_id

    def list_station_marks(self, survey_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM station_marks WHERE survey_id = ? ORDER BY sequence_no ASC", (survey_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def station_marks_pairs(self, survey_id: str) -> list[tuple[int, float]]:
        return [(int(m["sequence_no"]), float(m["station_m"])) for m in self.list_station_marks(survey_id)]

    def delete_station_mark(self, mark_id: int) -> bool:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM station_marks WHERE id = ?", (int(mark_id),)).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM station_marks WHERE id = ?", (int(mark_id),))
            _insert_event(
                conn,
                "station_mark_deleted",
                f"Station mark for sequence {row['sequence_no']} removed.",
                survey_id=row["survey_id"],
                details={"mark_id": int(mark_id)},
            )
        return True
