from __future__ import annotations

import math

import pandas as pd
import pytest

from acssls import config
from acssls.database import Database


def make_survey(db: Database, survey_id: str = "S-001", **overrides) -> str:
    data = {
        "survey_id": survey_id,
        "location": "Test span",
        "operator_id": "tester",
        "span_length_m": 20.0,
        "start_station_m": 0.0,
        "end_station_m": 20.0,
        "target_sampling_interval_s": 0.1,
        "reference_temperature_c": 20.0,
    }
    data.update(overrides)
    return db.create_survey(data)


class TestInitialisation:
    def test_factory_calibration_exists_and_is_active(self, db):
        cals = db.list_calibrations()
        assert len(cals) == 1
        assert cals[0]["name"] == "Factory default (uncalibrated)"
        active = db.get_active_calibration()
        assert active.id == cals[0]["id"]
        assert active.tof_scale == pytest.approx(1.0)

    def test_tables_created(self, db):
        with db.connection() as conn:
            names = {
                r["name"]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
        for table in ("surveys", "raw_sensor_readings", "processed_readings", "calibration_records", "system_events", "station_marks"):
            assert table in names

    def test_reopening_same_path_preserves_data(self, tmp_path):
        path = tmp_path / "reopen.db"
        first = Database(path)
        make_survey(first, "KEEP-1")
        second = Database(path)
        assert second.get_survey("KEEP-1") is not None
        assert len(second.list_calibrations()) == 1


class TestCalibrationRecords:
    def test_create_and_activate(self, db):
        new_id = db.create_calibration(
            {"name": "Bench A", "tof_scale": 0.99, "tof_offset_m": 0.01, "ultrasonic_offset_m": -0.008, "complementary_alpha": 0.95},
            activate=True,
            source="test",
        )
        active = db.get_active_calibration()
        assert active.id == new_id
        assert active.name == "Bench A"
        assert active.tof_scale == pytest.approx(0.99)
        assert active.tof_offset_m == pytest.approx(0.01)
        assert active.ultrasonic_offset_m == pytest.approx(-0.008)
        assert active.complementary_alpha == pytest.approx(0.95)
        flags = {c["id"]: c["is_active"] for c in db.list_calibrations()}
        assert list(flags.values()).count(1) == 1
        assert flags[new_id] == 1

    def test_create_inactive_keeps_current_active(self, db):
        before = db.get_active_calibration().id
        new_id = db.create_calibration({"name": "Bench B"}, activate=False)
        assert db.get_active_calibration().id == before
        assert db.get_calibration(new_id).is_active is False

    def test_activate_switches_active_record(self, db):
        first = db.create_calibration({"name": "C1"}, activate=False)
        second = db.create_calibration({"name": "C2"}, activate=True)
        db.activate_calibration(first)
        assert db.get_active_calibration().id == first
        actives = [c for c in db.list_calibrations() if c["is_active"]]
        assert [c["id"] for c in actives] == [first]
        assert db.get_calibration(second).is_active is False

    def test_activate_unknown_raises(self, db):
        with pytest.raises(ValueError):
            db.activate_calibration(9999)

    def test_validation_errors(self, db):
        with pytest.raises(ValueError):
            db.create_calibration({"name": "  "})
        with pytest.raises(ValueError):
            db.create_calibration({"name": "Bad alpha", "complementary_alpha": 1.5})
        with pytest.raises(ValueError):
            db.create_calibration({"name": "Zero scale", "tof_scale": 0.0})
        with pytest.raises(ValueError):
            db.create_calibration({"name": "Bad temp", "reference_temperature_c": 500})
        with pytest.raises(ValueError):
            db.create_calibration({"name": "Non numeric", "tof_scale": "abc"})
        with pytest.raises(ValueError):
            db.create_calibration({"name": "Non finite", "tof_offset_m": float("nan")})

    def test_calibration_events_logged(self, db):
        new_id = db.create_calibration({"name": "Logged"}, activate=True, source="test")
        events = db.list_events(limit=20)
        types = [e["event_type"] for e in events]
        assert "calibration_created" in types
        created = next(e for e in events if e["event_type"] == "calibration_created")
        assert new_id == 2
        db.activate_calibration(1)
        assert any(e["event_type"] == "calibration_activated" for e in db.list_events(limit=20))

    def test_get_active_falls_back_when_nothing_active(self, db):
        with db.connection() as conn:
            conn.execute("UPDATE calibration_records SET is_active = 0")
        cal = db.get_active_calibration()
        assert cal.id == 1


class TestSurveyLifecycle:
    def test_create_survey_defaults(self, db):
        sid = make_survey(db)
        assert sid == "S-001"
        row = db.get_survey(sid)
        assert row["status"] == "planned"
        assert row["is_simulated"] == 0
        assert row["calibration_id"] == db.get_active_calibration().id
        assert row["started_at"] is None
        assert row["ended_at"] is None
        assert row["created_at"] and row["updated_at"]

    def test_create_survey_simulated_flag_and_ref_height(self, db):
        make_survey(db, "SIM-1", is_simulated=True, reference_sensor_height_m=0.30)
        row = db.get_survey("SIM-1")
        assert row["is_simulated"] == 1
        assert row["reference_sensor_height_m"] == pytest.approx(0.30)

    def test_create_survey_validation(self, db):
        with pytest.raises(ValueError):
            make_survey(db, "")
        with pytest.raises(ValueError):
            make_survey(db, "BAD-SPAN", span_length_m=0)
        with pytest.raises(ValueError):
            make_survey(db, "BAD-END", start_station_m=5.0, end_station_m=5.0)
        with pytest.raises(ValueError):
            make_survey(db, "BAD-INT", target_sampling_interval_s=0)
        with pytest.raises(ValueError):
            make_survey(db, "BAD-REF", reference_sensor_height_m=-1.0)
        with pytest.raises(ValueError):
            make_survey(db, "BAD-CAL", calibration_id=999)
        with pytest.raises(ValueError):
            make_survey(db, "BAD-TEMP", reference_temperature_c=200)
        make_survey(db, "DUP-1")
        with pytest.raises(ValueError):
            make_survey(db, "DUP-1")

    def test_survey_without_ref_height_stores_null(self, db):
        make_survey(db, "NO-REF")
        assert db.get_survey("NO-REF")["reference_sensor_height_m"] is None

    def test_status_transitions(self, db):
        make_survey(db, "LIFE-1")
        assert db.set_survey_status("LIFE-1", "running") == "running"
        row = db.get_survey("LIFE-1")
        assert row["status"] == "running" and row["started_at"] is not None
        started = row["started_at"]
        assert db.set_survey_status("LIFE-1", "paused") == "paused"
        assert db.set_survey_status("LIFE-1", "running") == "running"
        assert db.get_survey("LIFE-1")["started_at"] == started
        assert db.set_survey_status("LIFE-1", "completed") == "completed"
        final = db.get_survey("LIFE-1")
        assert final["ended_at"] is not None

    def test_invalid_transitions(self, db):
        make_survey(db, "LIFE-2")
        with pytest.raises(ValueError):
            db.set_survey_status("LIFE-2", "completed")
        with pytest.raises(ValueError):
            db.set_survey_status("LIFE-2", "paused")
        with pytest.raises(ValueError):
            db.set_survey_status("LIFE-2", "flying")
        with pytest.raises(ValueError):
            db.set_survey_status("MISSING", "running")
        db.set_survey_status("LIFE-2", "running")
        db.set_survey_status("LIFE-2", "completed")
        with pytest.raises(ValueError):
            db.set_survey_status("LIFE-2", "running")
        # same status is a no-op, not an error
        assert db.set_survey_status("LIFE-2", "completed") == "completed"

    def test_status_change_logged(self, db):
        make_survey(db, "LIFE-3")
        db.set_survey_status("LIFE-3", "running", source="test")
        events = db.list_events(limit=10, survey_id="LIFE-3", event_type="survey_status_changed")
        assert len(events) == 1
        assert "running" in events[0]["message"]

    def test_default_survey_prefers_running(self, db):
        make_survey(db, "A-1")
        make_survey(db, "A-2")
        make_survey(db, "A-3")
        db.set_survey_status("A-1", "running")
        assert db.default_survey_id() == "A-1"
        assert db.default_survey_id() in [s["survey_id"] for s in db.list_surveys()]


class TestRawAndProcessedStorage:
    def _raw(self, db: Database, survey_id: str, seq: int, ts: int, **overrides) -> int:
        data = {
            "survey_id": survey_id,
            "device_id": "ROVER_01",
            "sequence_no": seq,
            "timestamp_ms": ts,
            "tof_distance_mm": 850.0,
            "tof_status": "valid",
            "ultrasonic_distance_cm": 85.8,
            "ultrasonic_echo_time_us": 5000.0,
            "ultrasonic_status": "valid",
            "accel_x_g": 0.0,
            "accel_y_g": 0.0,
            "accel_z_g": 1.0,
            "gyro_x_dps": 0.0,
            "gyro_y_dps": 0.0,
            "gyro_z_dps": 0.0,
            "raw_json": '{"sequence":%d}' % seq,
            "received_at": "2026-01-01T00:00:00+00:00",
            "is_simulated": 0,
            "source": "test",
        }
        data.update(overrides)
        return db.insert_raw(data)

    def test_insert_and_fetch_raw(self, db):
        make_survey(db, "RAW-1")
        rid = self._raw(db, "RAW-1", 0, 1000)
        assert db.count_raw("RAW-1") == 1
        assert db.raw_exists("RAW-1", "ROVER_01", 0) is True
        assert db.max_sequence("RAW-1") == 0
        assert db.min_timestamp("RAW-1") == 1000
        latest = db.get_latest_raw("RAW-1")
        assert latest["id"] == rid
        assert latest["raw_json"] == '{"sequence":0}'
        df = db.fetch_raw_df("RAW-1")
        assert list(df["sequence_no"]) == [0]

    def test_duplicate_raw_rejected_by_database(self, db):
        make_survey(db, "RAW-2")
        self._raw(db, "RAW-2", 3, 1000)
        with pytest.raises(Exception):
            self._raw(db, "RAW-2", 3, 1001)

    def test_processed_requires_raw_and_is_unique(self, db):
        make_survey(db, "PROC-1")
        rid = self._raw(db, "PROC-1", 0, 1000)
        base = {
            "raw_id": rid,
            "survey_id": "PROC-1",
            "device_id": "ROVER_01",
            "sequence_no": 0,
            "timestamp_ms": 1000,
            "time_s": 0.0,
            "station_m": 0.5,
            "tof_corrected_m": 0.85,
            "ultrasonic_raw_m": 0.858,
            "ultrasonic_corrected_m": 0.85,
            "tilt_tof_m": 0.85,
            "tilt_ultrasonic_m": 0.85,
            "sensor_diff_m": 0.0,
            "sensor_abs_diff_m": 0.0,
            "sensor_pct_diff": 0.0,
            "pitch_deg": 1.0,
            "roll_deg": 0.5,
            "pitch_acc_deg": 1.0,
            "roll_acc_deg": 0.5,
            "accel_x_g": 0.0,
            "accel_y_g": 0.0,
            "accel_z_g": 1.0,
            "gyro_x_dps": 0.0,
            "gyro_y_dps": 0.0,
            "gyro_z_dps": 0.0,
            "accel_magnitude_g": 1.0,
            "is_valid": 1,
            "is_outlier": 0,
            "quality_flags": "[]",
            "calibration_id": 1,
            "processed_at": "2026-01-01T00:00:00+00:00",
            "is_simulated": 0,
        }
        pid = db.insert_processed(base)
        assert db.get_last_processed("PROC-1")["id"] == pid
        with pytest.raises(Exception):
            db.insert_processed(base)

    def test_empty_processed_df_has_station_columns(self, db):
        make_survey(db, "EMPTY-1")
        df = db.fetch_processed_df("EMPTY-1")
        assert df.empty
        assert "manual_station_m" in df.columns
        assert "station_source" in df.columns


class TestStationMarks:
    def test_add_list_delete(self, db):
        make_survey(db, "MARK-1")
        mid = db.add_station_mark("MARK-1", 10, 2.0, note="post 1", source="test")
        marks = db.list_station_marks("MARK-1")
        assert len(marks) == 1
        assert marks[0]["id"] == mid
        assert marks[0]["sequence_no"] == 10
        assert marks[0]["station_m"] == pytest.approx(2.0)
        assert db.station_marks_pairs("MARK-1") == [(10, 2.0)]
        assert db.delete_station_mark(mid) is True
        assert db.list_station_marks("MARK-1") == []
        assert db.delete_station_mark(mid) is False

    def test_duplicate_sequence_rejected(self, db):
        make_survey(db, "MARK-2")
        db.add_station_mark("MARK-2", 5, 1.0)
        with pytest.raises(ValueError):
            db.add_station_mark("MARK-2", 5, 1.2)

    def test_validation(self, db):
        make_survey(db, "MARK-3")
        with pytest.raises(ValueError):
            db.add_station_mark("NOPE", 1, 1.0)
        with pytest.raises(ValueError):
            db.add_station_mark("MARK-3", -1, 1.0)
        with pytest.raises(ValueError):
            db.add_station_mark("MARK-3", 1, float("inf"))

    def test_fetch_processed_merges_manual_stations(self, db):
        make_survey(db, "MERGE-1")
        for seq in (0, 5, 10):
            rid = db.insert_raw(
                {
                    "survey_id": "MERGE-1",
                    "device_id": "ROVER_01",
                    "sequence_no": seq,
                    "timestamp_ms": 1000 + seq * 100,
                    "tof_distance_mm": 850.0,
                    "tof_status": "valid",
                    "ultrasonic_distance_cm": 85.0,
                    "ultrasonic_echo_time_us": 5000.0,
                    "ultrasonic_status": "valid",
                    "accel_x_g": 0.0,
                    "accel_y_g": 0.0,
                    "accel_z_g": 1.0,
                    "gyro_x_dps": 0.0,
                    "gyro_y_dps": 0.0,
                    "gyro_z_dps": 0.0,
                    "raw_json": "{}",
                    "received_at": "2026-01-01T00:00:00+00:00",
                    "is_simulated": 0,
                    "source": "test",
                }
            )
            db.insert_processed(
                {
                    "raw_id": rid,
                    "survey_id": "MERGE-1",
                    "device_id": "ROVER_01",
                    "sequence_no": seq,
                    "timestamp_ms": 1000 + seq * 100,
                    "time_s": seq * 0.1,
                    "station_m": None,
                    "processed_at": "2026-01-01T00:00:00+00:00",
                }
            )
        db.add_station_mark("MERGE-1", 0, 0.0)
        db.add_station_mark("MERGE-1", 10, 2.0)
        df = db.fetch_processed_df("MERGE-1")
        assert list(df["station_m"]) == pytest.approx([0.0, 1.0, 2.0])
        assert list(df["station_source"]) == ["manual mark", "manual mark", "manual mark"]

    def test_fetch_processed_without_marks_leaves_nan(self, db):
        make_survey(db, "MERGE-2")
        for seq in (0, 1):
            rid = db.insert_raw(
                {
                    "survey_id": "MERGE-2",
                    "device_id": "ROVER_01",
                    "sequence_no": seq,
                    "timestamp_ms": 1000 + seq * 100,
                    "tof_distance_mm": 850.0,
                    "tof_status": "valid",
                    "ultrasonic_distance_cm": 85.0,
                    "ultrasonic_echo_time_us": 5000.0,
                    "ultrasonic_status": "valid",
                    "accel_x_g": 0.0,
                    "accel_y_g": 0.0,
                    "accel_z_g": 1.0,
                    "gyro_x_dps": 0.0,
                    "gyro_y_dps": 0.0,
                    "gyro_z_dps": 0.0,
                    "raw_json": "{}",
                    "received_at": "2026-01-01T00:00:00+00:00",
                    "is_simulated": 0,
                    "source": "test",
                }
            )
            db.insert_processed(
                {
                    "raw_id": rid,
                    "survey_id": "MERGE-2",
                    "device_id": "ROVER_01",
                    "sequence_no": seq,
                    "timestamp_ms": 1000 + seq * 100,
                    "time_s": seq * 0.1,
                    "station_m": None,
                    "processed_at": "2026-01-01T00:00:00+00:00",
                }
            )
        df = db.fetch_processed_df("MERGE-2")
        assert df["station_m"].isna().all()
        assert list(df["station_source"]) == ["", ""]

    def test_telemetry_station_takes_precedence_over_manual(self, db):
        make_survey(db, "MERGE-3")
        rid = db.insert_raw(
            {
                "survey_id": "MERGE-3",
                "device_id": "ROVER_01",
                "sequence_no": 0,
                "timestamp_ms": 1000,
                "tof_distance_mm": 850.0,
                "tof_status": "valid",
                "ultrasonic_distance_cm": 85.0,
                "ultrasonic_echo_time_us": 5000.0,
                "ultrasonic_status": "valid",
                "accel_x_g": 0.0,
                "accel_y_g": 0.0,
                "accel_z_g": 1.0,
                "gyro_x_dps": 0.0,
                "gyro_y_dps": 0.0,
                "gyro_z_dps": 0.0,
                "raw_json": "{}",
                "received_at": "2026-01-01T00:00:00+00:00",
                "is_simulated": 0,
                "source": "test",
            }
        )
        db.insert_processed(
            {
                "raw_id": rid,
                "survey_id": "MERGE-3",
                "device_id": "ROVER_01",
                "sequence_no": 0,
                "timestamp_ms": 1000,
                "time_s": 0.0,
                "station_m": 1.25,
                "processed_at": "2026-01-01T00:00:00+00:00",
            }
        )
        db.add_station_mark("MERGE-3", 0, 9.99)
        df = db.fetch_processed_df("MERGE-3")
        assert df["station_m"].iloc[0] == pytest.approx(1.25)
        assert df["station_source"].iloc[0] == "telemetry"


class TestReprocessing:
    def test_reprocess_from_raw_with_new_calibration(self, fresh_sample_db):
        db, ids = fresh_sample_db
        sid = ids[0]
        before = db.fetch_processed_df(sid)
        count = db.reprocess_survey(sid, calibration_id=1, source="test")
        after = db.fetch_processed_df(sid)
        assert count == len(after) == len(before)
        assert db.count_raw(sid) == len(before)
        assert set(after["calibration_id"].dropna().astype(int)) == {1}
        assert db.get_survey(sid)["calibration_id"] == 1
        # factory calibration (zero offsets) yields a larger TOF/US disagreement than the sample calibration
        assert after["sensor_abs_diff_m"].mean() > before["sensor_abs_diff_m"].mean()
        # raw rows untouched
        raw_json_after = db.fetch_raw_df(sid)["raw_json"].tolist()
        assert len(raw_json_after) == len(before)
        assert any(e["event_type"] == "survey_reprocessed" for e in db.list_events(limit=30, survey_id=sid))

    def test_reprocess_empty_survey(self, db):
        make_survey(db, "EMPTY-R")
        assert db.reprocess_survey("EMPTY-R", calibration_id=1) == 0
        assert db.get_survey("EMPTY-R")["calibration_id"] == 1

    def test_reprocess_unknown_survey_raises(self, db):
        with pytest.raises(ValueError):
            db.reprocess_survey("MISSING", calibration_id=1)

    def test_refresh_outliers_idempotent(self, fresh_sample_db):
        db, ids = fresh_sample_db
        sid = ids[1]
        first = db.refresh_outliers(sid)
        second = db.refresh_outliers(sid)
        assert first == second >= 1
        df = db.fetch_processed_df(sid)
        flagged = df[df["is_outlier"] == 1]
        assert len(flagged) == first
        assert flagged["quality_flags"].str.contains(config.FLAG_OUTLIER).all()
        assert set(df["calibration_id"].dropna().astype(int)) == {db.get_survey(sid)["calibration_id"]}
