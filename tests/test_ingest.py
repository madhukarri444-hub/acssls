from __future__ import annotations

import json

import pytest

from acssls import config, processing
from acssls.database import Database
from acssls.ingest import ingest_packet, ingest_payload
from acssls.telemetry import TelemetryPacket


def make_packet(
    survey_id: str = "ING-1",
    seq: int = 0,
    ts: int = 1_000_000,
    *,
    tof_mm: float | None = 850.0,
    tof_status: str = "valid",
    echo_us: float | None = 5000.0,
    us_status: str = "valid",
    device_id: str = "ROVER_01",
    az: float = 1.0,
) -> TelemetryPacket:
    return TelemetryPacket(
        survey_id=survey_id,
        device_id=device_id,
        sequence=seq,
        timestamp_ms=ts,
        tof_distance_mm=tof_mm,
        tof_status=tof_status,
        ultrasonic_distance_cm=None if echo_us is None else echo_us * 1e-6 * 343.42 / 2 * 100,
        ultrasonic_echo_time_us=echo_us,
        ultrasonic_status=us_status,
        accel_x_g=0.0,
        accel_y_g=0.0,
        accel_z_g=az,
        gyro_x_dps=0.0,
        gyro_y_dps=0.0,
        gyro_z_dps=0.0,
    )


def new_survey(db: Database, survey_id: str = "ING-1", **overrides) -> str:
    data = {
        "survey_id": survey_id,
        "span_length_m": 20.0,
        "start_station_m": 0.0,
        "end_station_m": 20.0,
        "target_sampling_interval_s": 0.1,
        "reference_temperature_c": 20.0,
    }
    data.update(overrides)
    return db.create_survey(data)


def proc_rows(db: Database, survey_id: str = "ING-1") -> list[dict]:
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT * FROM processed_readings WHERE survey_id = ? ORDER BY sequence_no", (survey_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def flags_of(row: dict) -> list[str]:
    return processing.parse_flags(row["quality_flags"])


class TestIngestValidPacket:
    def test_raw_and_processed_created(self, db):
        new_survey(db)
        packet = make_packet(seq=0, ts=1_000_000)
        result = ingest_packet(db, packet, source="test")
        assert result.status == "accepted"
        assert result.raw_id is not None and result.processed_id is not None
        assert db.count_raw("ING-1") == 1
        raw = db.get_latest_raw("ING-1")
        assert json.loads(raw["raw_json"]) == packet.to_payload()
        proc = proc_rows(db)
        assert len(proc) == 1
        row = proc[0]
        assert row["calibration_id"] == db.get_active_calibration().id
        assert row["tof_corrected_m"] == pytest.approx(0.85)
        assert row["is_valid"] == 1
        assert row["is_outlier"] == 0
        assert flags_of(row) == []
        assert row["pitch_deg"] == pytest.approx(0.0, abs=1e-9)
        assert row["accel_magnitude_g"] == pytest.approx(1.0)

    def test_raw_json_preserved_verbatim_through_ingest_payload(self, db):
        new_survey(db)
        payload = make_packet(seq=0, ts=1_000_000).to_payload()
        payload["vendor_extra_field"] = {"kept": True}
        text = json.dumps(payload)
        result = ingest_payload(db, text, source="mqtt")
        assert result.status == "accepted"
        raw = db.get_latest_raw("ING-1")
        assert json.loads(raw["raw_json"]) == payload
        # the exact received bytes/text are preserved, including unknown fields and formatting
        assert raw["raw_json"] == text
        assert "vendor_extra_field" in raw["raw_json"]

    def test_is_simulated_flag_propagates(self, db):
        new_survey(db)
        ingest_packet(db, make_packet(seq=0), is_simulated=True, source="simulator")
        assert db.get_latest_raw("ING-1")["is_simulated"] == 1
        assert proc_rows(db)[0]["is_simulated"] == 1

    def test_time_s_is_relative_to_first_packet(self, db):
        new_survey(db)
        ingest_packet(db, make_packet(seq=0, ts=5_000_000))
        ingest_packet(db, make_packet(seq=1, ts=5_000_250))
        rows = proc_rows(db)
        assert rows[0]["time_s"] == pytest.approx(0.0)
        assert rows[1]["time_s"] == pytest.approx(0.25)

    def test_survey_does_not_need_running_status(self, db):
        new_survey(db)  # planned
        assert ingest_packet(db, make_packet(seq=0)).status == "accepted"


class TestRejections:
    def test_unknown_survey_rejected_and_logged(self, db):
        result = ingest_packet(db, make_packet(survey_id="GHOST", seq=0), source="test")
        assert result.status == "rejected"
        assert "Unknown survey_id" in result.reason
        with db.connection() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM raw_sensor_readings").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM processed_readings").fetchone()["c"] == 0
        events = db.list_events(limit=10, event_type="unknown_survey")
        assert len(events) == 1
        assert events[0]["severity"] == "warning"

    def test_duplicate_sequence_rejected_without_overwrite(self, db):
        new_survey(db)
        first = ingest_packet(db, make_packet(seq=0, ts=1_000_000, tof_mm=850.0))
        assert first.status == "accepted"
        dup = ingest_packet(db, make_packet(seq=0, ts=1_000_100, tof_mm=999.0))
        assert dup.status == "duplicate"
        assert dup.raw_id == first.raw_id
        assert db.count_raw("ING-1") == 1
        assert proc_rows(db)[0]["tof_corrected_m"] == pytest.approx(0.85)
        assert any(e["event_type"] == "duplicate_packet" for e in db.list_events(limit=10))

    def test_duplicate_is_per_device(self, db):
        new_survey(db)
        ingest_packet(db, make_packet(seq=0, device_id="ROVER_01"))
        assert ingest_packet(db, make_packet(seq=0, device_id="ROVER_02")).status == "accepted"
        assert db.count_raw("ING-1") == 2

    def test_malformed_payload_rejected_and_logged(self, db):
        result = ingest_payload(db, '{"schema_version": 1, "survey_id": "ING-1"}', source="mqtt")
        assert result.status == "rejected"
        assert "device_id is required" in result.reason
        assert "mpu6050.accel_x_g is required" in result.reason
        events = db.list_events(limit=10, event_type="telemetry_rejected")
        assert len(events) == 1 and events[0]["severity"] == "warning"
        assert db.count_raw("ING-1") == 0

    def test_malformed_json_rejected(self, db):
        assert ingest_payload(db, "not json at all", source="mqtt").status == "rejected"


class TestQualityFlags:
    def test_sequence_gap_flagged_and_logged(self, db):
        new_survey(db)
        ingest_packet(db, make_packet(seq=0, ts=1_000_000))
        result = ingest_packet(db, make_packet(seq=3, ts=1_000_300))
        assert result.status == "accepted"
        assert config.FLAG_SEQUENCE_GAP in result.flags
        rows = proc_rows(db)
        gap_row = next(r for r in rows if r["sequence_no"] == 3)
        assert config.FLAG_SEQUENCE_GAP in flags_of(gap_row)
        assert gap_row["is_valid"] == 1  # warning only: data still usable
        events = db.list_events(limit=10, event_type="sequence_gap")
        assert len(events) == 1
        assert "2 packet(s) missing between 0 and 3" in events[0]["message"]

    def test_out_of_order_flag(self, db):
        new_survey(db)
        ingest_packet(db, make_packet(seq=0, ts=1_000_000))
        ingest_packet(db, make_packet(seq=2, ts=1_000_200))
        result = ingest_packet(db, make_packet(seq=1, ts=1_000_100))
        assert result.status == "accepted"
        assert config.FLAG_OUT_OF_ORDER in result.flags
        assert config.FLAG_NON_MONOTONIC in result.flags
        row = next(r for r in proc_rows(db) if r["sequence_no"] == 1)
        assert config.FLAG_OUT_OF_ORDER in flags_of(row)
        assert any(e["event_type"] == "out_of_order_packet" for e in db.list_events(limit=10))

    def test_non_monotonic_timestamp_flagged(self, db):
        new_survey(db)
        ingest_packet(db, make_packet(seq=0, ts=2_000_000))
        result = ingest_packet(db, make_packet(seq=1, ts=1_999_000))
        assert result.status == "accepted"
        assert config.FLAG_NON_MONOTONIC in result.flags
        row = next(r for r in proc_rows(db) if r["sequence_no"] == 1)
        assert config.FLAG_NON_MONOTONIC in flags_of(row)

    def test_invalid_tof_status_flagged_not_replaced(self, db):
        new_survey(db)
        packet = make_packet(seq=0, tof_mm=850.0, tof_status="invalid")
        result = ingest_packet(db, packet)
        assert result.status == "accepted"
        row = proc_rows(db)[0]
        flags = flags_of(row)
        assert config.FLAG_TOF_INVALID_STATUS in flags
        assert row["is_valid"] == 0
        # Never fabricate a corrected value from an invalid reading
        assert row["tof_corrected_m"] is None
        assert row["tilt_tof_m"] is None
        # Raw value is still preserved exactly as received
        raw = db.get_latest_raw("ING-1")
        assert raw["tof_distance_mm"] == pytest.approx(850.0)
        assert raw["tof_status"] == "invalid"

    def test_timeout_and_out_of_range_flags(self, db):
        new_survey(db)
        ingest_packet(db, make_packet(seq=0, tof_mm=None, tof_status="timeout"))
        ingest_packet(db, make_packet(seq=1, tof_mm=5200.0, tof_status="valid"), )
        ingest_packet(db, make_packet(seq=2, echo_us=None, us_status="out_of_range"))
        rows = {r["sequence_no"]: r for r in proc_rows(db)}
        assert config.FLAG_TOF_MISSING in flags_of(rows[0])
        assert rows[0]["is_valid"] == 0 and rows[0]["tof_corrected_m"] is None
        assert config.FLAG_TOF_OUT_OF_RANGE in flags_of(rows[1])
        assert config.FLAG_U_MISSING in flags_of(rows[2])
        assert rows[2]["ultrasonic_corrected_m"] is None

    def test_sensor_disagreement_warning(self, db):
        new_survey(db)
        # TOF 0.85 m vs ultrasonic 5000 us -> 0.85855 m raw; with factory calibration the
        # difference is ~8.55 mm (below 30 mm). Use a larger mismatch: 6500 us -> ~1.116 m.
        ingest_packet(db, make_packet(seq=0, tof_mm=850.0, echo_us=6500.0))
        row = proc_rows(db)[0]
        assert config.FLAG_DISAGREEMENT in flags_of(row)
        assert row["sensor_abs_diff_m"] > 0.2
        # both readings were individually valid, so the packet stays usable
        assert row["is_valid"] == 1

    def test_outlier_spike_flagged_and_isolated(self, db):
        new_survey(db)
        for seq in range(5):
            tof = 1200.0 if seq == 3 else 850.0
            ingest_packet(db, make_packet(seq=seq, ts=1_000_000 + seq * 100, tof_mm=tof))
        rows = proc_rows(db)
        by_seq = {r["sequence_no"]: r for r in rows}
        assert by_seq[3]["is_outlier"] == 1
        assert config.FLAG_OUTLIER in flags_of(by_seq[3])
        for seq in (0, 1, 2, 4):
            assert by_seq[seq]["is_outlier"] == 0
        # the raw spike is preserved; nothing is smoothed away or replaced
        assert by_seq[3]["tof_corrected_m"] == pytest.approx(1.2)

    def test_calibration_is_applied_when_ingesting(self, db):
        cal_id = db.create_calibration(
            {"name": "Offset +10 mm", "tof_offset_m": 0.010, "ultrasonic_offset_m": 0.0}, activate=True
        )
        new_survey(db)
        ingest_packet(db, make_packet(seq=0, tof_mm=850.0))
        row = proc_rows(db)[0]
        assert row["calibration_id"] == cal_id
        assert row["tof_corrected_m"] == pytest.approx(0.86)

    def test_survey_calibration_takes_precedence_over_active(self, db):
        cal_survey = db.create_calibration({"name": "Survey cal", "tof_offset_m": 0.020}, activate=False)
        db.create_calibration({"name": "Active cal", "tof_offset_m": 0.050}, activate=True)
        new_survey(db, calibration_id=cal_survey)
        ingest_packet(db, make_packet(seq=0, tof_mm=850.0))
        row = proc_rows(db)[0]
        assert row["calibration_id"] == cal_survey
        assert row["tof_corrected_m"] == pytest.approx(0.87)
