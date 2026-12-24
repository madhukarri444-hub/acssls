from __future__ import annotations

import io
import json

import pandas as pd
import pytest

from acssls import analytics, config, reporting
from acssls.ingest import ingest_packet
from acssls.telemetry import TelemetryPacket


class TestSummarizeSurvey:
    def test_summary_keys(self, sample_db):
        db, ids = sample_db
        summary = reporting.summarize_survey(db, ids[0])
        for key in ("survey", "raw_df", "proc_df", "calibration", "marks", "events", "quality", "vibration"):
            assert key in summary
        assert summary["survey"]["survey_id"] == ids[0]
        assert len(summary["raw_df"]) == len(summary["proc_df"]) == 158
        assert summary["quality"]["valid_packets"] == 155
        assert summary["calibration"].name.startswith("Simulated bench calibration")

    def test_summary_unknown_survey_raises(self, db):
        with pytest.raises(ValueError):
            reporting.summarize_survey(db, "MISSING")


class TestCsvExports:
    def test_raw_csv(self, sample_db):
        db, ids = sample_db
        data = reporting.raw_csv_bytes(db, ids[0])
        assert data.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
        df = pd.read_csv(io.BytesIO(data), encoding="utf-8-sig")
        assert len(df) == 158
        assert {"survey_id", "device_id", "sequence_no", "timestamp_ms", "raw_json", "tof_status", "is_simulated"} <= set(df.columns)
        assert df["is_simulated"].eq(1).all()
        json.loads(df["raw_json"].iloc[0])

    def test_processed_csv_has_readable_flags(self, sample_db):
        db, ids = sample_db
        data = reporting.processed_csv_bytes(db, ids[0])
        assert data.startswith(b"\xef\xbb\xbf")
        df = pd.read_csv(io.BytesIO(data), encoding="utf-8-sig")
        assert len(df) == 158
        for col in (
            "tof_corrected_m",
            "ultrasonic_corrected_m",
            "tilt_tof_m",
            "pitch_deg",
            "roll_deg",
            "quality_flags",
            "flags_readable",
            "manual_station_m",
            "station_source",
            "calibration_id",
        ):
            assert col in df.columns, col
        flagged = df[df["quality_flags"] != "[]"]
        assert len(flagged) >= 5
        assert flagged["flags_readable"].str.len().gt(0).all()

    def test_events_csv(self, sample_db):
        db, ids = sample_db
        data = reporting.events_csv_bytes(db, ids[0])
        assert data.startswith(b"\xef\xbb\xbf")
        df = pd.read_csv(io.BytesIO(data), encoding="utf-8-sig")
        assert len(df) > 0
        assert "event_type" in df.columns
        assert "message" in df.columns

    def test_csv_exports_for_empty_survey(self, db):
        db.create_survey({"survey_id": "EMPTY-CSV"})
        assert reporting.raw_csv_bytes(db, "EMPTY-CSV").startswith(b"\xef\xbb\xbf")
        assert reporting.processed_csv_bytes(db, "EMPTY-CSV").startswith(b"\xef\xbb\xbf")
        assert reporting.events_csv_bytes(db, "EMPTY-CSV").startswith(b"\xef\xbb\xbf")


class TestPdfReport:
    def test_simulated_report(self, sample_db):
        db, ids = sample_db
        pdf = reporting.build_pdf_report(db, ids[0])
        assert pdf[:5] == b"%PDF-"
        assert len(pdf) > 8000
        assert b"SIMULATED" in pdf
        assert b"%%EOF" in pdf[-64:]

    def test_simulated_report_basename(self, sample_db):
        db, ids = sample_db
        name = reporting.report_basename(db.get_survey(ids[0]))
        assert name == "ACSSLS-SIM-001_SIMULATED_report"

    def test_real_survey_report_without_simulated_tag(self, db):
        db.create_survey(
            {
                "survey_id": "FIELD-REP-1",
                "location": "Field site",
                "operator_id": "tester",
                "span_length_m": 5.0,
                "start_station_m": 0.0,
                "end_station_m": 5.0,
                "reference_temperature_c": 20.0,
            }
        )
        for seq in range(6):
            packet = TelemetryPacket(
                survey_id="FIELD-REP-1",
                device_id="ROVER_01",
                sequence=seq,
                timestamp_ms=10_000 + seq * 100,
                tof_distance_mm=850.0 + seq,
                tof_status="valid",
                ultrasonic_distance_cm=85.1,
                ultrasonic_echo_time_us=4958.0,
                ultrasonic_status="valid",
                accel_x_g=0.01,
                accel_y_g=0.0,
                accel_z_g=1.0,
                gyro_x_dps=0.0,
                gyro_y_dps=0.0,
                gyro_z_dps=0.0,
            )
            ingest_packet(db, packet, is_simulated=False, source="test")
        name = reporting.report_basename(db.get_survey("FIELD-REP-1"))
        assert name == "FIELD-REP-1_report"
        assert "_SIMULATED" not in name
        pdf = reporting.build_pdf_report(db, "FIELD-REP-1")
        assert pdf[:5] == b"%PDF-"
        assert len(pdf) > 5000
        # The footer disclaimer about Phase 1 limits is always present
        assert b"Phase 1" in pdf

    def test_report_for_empty_survey_does_not_crash(self, db):
        db.create_survey({"survey_id": "EMPTY-PDF"})
        pdf = reporting.build_pdf_report(db, "EMPTY-PDF")
        assert pdf[:5] == b"%PDF-"
        assert len(pdf) > 1000

    def test_report_unknown_survey_raises(self, db):
        with pytest.raises(ValueError):
            reporting.build_pdf_report(db, "MISSING")

    def test_safe_slug(self):
        assert reporting.safe_slug("ACSSLS SIM/001") == "ACSSLS_SIM_001"
        assert reporting.safe_slug("") == "survey"
        assert reporting.safe_slug("///") == "survey"
