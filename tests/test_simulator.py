from __future__ import annotations

import math

import pytest

from acssls import analytics, calculations, config
from acssls.sample_data import ensure_sample_calibration, generate_sample_dataset
from acssls.simulator import generate_simulated_packets, sample_biases, simulated_station_marks
from acssls.telemetry import parse_telemetry


class TestGeneratePackets:
    def test_sequence_and_fields(self):
        packets = generate_simulated_packets("SIM-T", seed=42, timestamp_start_ms=1_000_000)
        assert len(packets) > 150
        seqs = [p.sequence for p in packets]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
        ts = [p.timestamp_ms for p in packets]
        assert ts == sorted(ts)
        for p in packets:
            assert p.survey_id == "SIM-T"
            assert p.station_m is None
            for v in (p.accel_x_g, p.accel_y_g, p.accel_z_g, p.gyro_x_dps, p.gyro_y_dps, p.gyro_z_dps):
                assert math.isfinite(v)
            # every packet round-trips through the MQTT JSON parser
            assert parse_telemetry(p.to_payload()) == p

    def test_deterministic_for_same_seed(self):
        a = generate_simulated_packets("SIM-T", seed=7, timestamp_start_ms=5_000)
        b = generate_simulated_packets("SIM-T", seed=7, timestamp_start_ms=5_000)
        assert [p.to_payload() for p in a] == [p.to_payload() for p in b]

    def test_different_seed_changes_noise(self):
        a = generate_simulated_packets("SIM-T", seed=7, timestamp_start_ms=5_000)
        b = generate_simulated_packets("SIM-T", seed=8, timestamp_start_ms=5_000)
        assert [p.to_payload() for p in a] != [p.to_payload() for p in b]

    def test_injected_faults(self):
        packets = generate_simulated_packets("SIM-T", seed=42, include_faults=True, timestamp_start_ms=0)
        statuses = {(p.tof_status, p.ultrasonic_status) for p in packets}
        assert ("invalid", "valid") in statuses
        assert ("valid", "timeout") in statuses
        assert any(p.tof_distance_mm == 5200.0 for p in packets)
        assert any(p.tof_distance_mm is None and p.tof_status == "invalid" for p in packets)
        assert any(p.ultrasonic_echo_time_us is None and p.ultrasonic_status == "timeout" for p in packets)
        # missing sequences leave gaps in the sequence numbering
        seqs = [p.sequence for p in packets]
        full = generate_simulated_packets("SIM-T", seed=42, include_faults=False, timestamp_start_ms=0)
        assert len(packets) < len(full)
        assert set(range(full[-1].sequence + 1)) - set(seqs)  # at least one missing sequence

    def test_no_faults_mode_is_clean(self):
        packets = generate_simulated_packets("SIM-T", seed=42, include_faults=False, timestamp_start_ms=0)
        assert all(p.tof_status == "valid" and p.ultrasonic_status == "valid" for p in packets)
        assert all(p.tof_distance_mm is not None and p.ultrasonic_echo_time_us is not None for p in packets)
        assert [p.sequence for p in packets] == list(range(len(packets)))

    def test_calibration_biases_are_recoverable(self):
        cal = calculations.Calibration(
            name="sim cal",
            tof_scale=1.0,
            tof_offset_m=0.0,
            ultrasonic_offset_m=-0.008,
            accel_bias_x_g=0.015,
            accel_bias_y_g=-0.010,
            accel_bias_z_g=0.020,
            gyro_bias_x_dps=0.30,
            gyro_bias_y_dps=-0.20,
            gyro_bias_z_dps=0.10,
            reference_temperature_c=20.0,
            complementary_alpha=0.98,
        )
        packets = generate_simulated_packets("SIM-T", calibration=cal, seed=3, include_faults=False, timestamp_start_ms=0)
        # With the matching calibration, corrected TOF and ultrasonic agree closely
        diffs = []
        for p in packets:
            tof = calculations.tof_corrected_distance_m(p.tof_distance_mm, cal)
            raw_u = calculations.ultrasonic_round_trip_distance_m(p.ultrasonic_echo_time_us, 20.0)
            u = calculations.ultrasonic_corrected_distance_m(raw_u, cal)
            diffs.append(abs(u - tof))
        assert sum(diffs) / len(diffs) < 0.003

    def test_invalid_parameters(self):
        with pytest.raises(ValueError):
            generate_simulated_packets("SIM-T", interval_s=0)
        assert simulated_station_marks(span_m=4.0, mark_spacing_m=2.0, speed_mps=1.0, interval_s=0.1) == [
            (0, 0.0),
            (20, 2.0),
            (40, 4.0),
        ]

    def test_sample_biases_contains_all_calibration_keys(self):
        bias = sample_biases()
        for key in calculations.Calibration.field_names():
            if key in {"name", "notes"}:
                continue
            assert key in bias, key


class TestSampleDataset:
    def test_generate_sample_dataset(self, db):
        ids = generate_sample_dataset(db)
        assert ids == ["ACSSLS-SIM-001", "ACSSLS-SIM-002"]
        assert ensure_sample_calibration(db) == db.get_survey(ids[0])["calibration_id"]
        for sid in ids:
            survey = db.get_survey(sid)
            assert survey["is_simulated"] == 1
            assert survey["status"] == "completed"
            assert survey["started_at"] is not None and survey["ended_at"] is not None
            raw = db.fetch_raw_df(sid)
            proc = db.fetch_processed_df(sid)
            assert len(raw) == len(proc) == 158
            assert raw["is_simulated"].eq(1).all()
            assert proc["is_simulated"].eq(1).all()

            summary = analytics.quality_summary(raw, proc)
            assert summary["packets_received"] == 158
            assert summary["missing_packets"] == 3
            assert summary["valid_packets"] == 155
            assert summary["invalid_packets"] == 3
            assert summary["outliers"] == 1
            assert 90.0 <= summary["quality_score"] <= 100.0

            # manual SIMULATED station marks exist and were interpolated onto readings
            marks = db.list_station_marks(sid)
            assert len(marks) == 11
            assert all(m["is_simulated"] == 1 for m in marks)
            assert proc["station_m"].notna().any()
            assert (proc["station_source"] == "manual mark").any()
            station = proc["station_m"].dropna()
            assert station.min() >= 0.0 and station.max() <= 20.0 + 1e-6

            # limits are labelled as manual: nothing outside marks is extrapolated
            outside = proc[proc["sequence_no"] > max(m["sequence_no"] for m in marks)]
            if len(outside):
                assert outside["station_m"].isna().all()

    def test_sample_dataset_idempotent(self, db):
        first = generate_sample_dataset(db)
        counts = {sid: db.count_raw(sid) for sid in first}
        second = generate_sample_dataset(db)
        assert second == first
        assert {sid: db.count_raw(sid) for sid in second} == counts
        assert len(db.list_surveys()) == 2

    def test_without_faults_has_full_quality(self, db):
        from acssls.sample_data import create_sample_survey

        sid = create_sample_survey(db, survey_id="SIM-CLEAN", include_faults=False)
        raw = db.fetch_raw_df(sid)
        proc = db.fetch_processed_df(sid)
        summary = analytics.quality_summary(raw, proc)
        assert summary["missing_packets"] == 0
        assert summary["valid_packets"] == len(raw)
        assert summary["invalid_packets"] == 0
        assert summary["outliers"] == 0
        assert summary["quality_score"] == pytest.approx(100.0)

    def test_non_simulated_survey_has_no_simulated_flag(self, db):
        from acssls.sample_data import create_sample_survey

        sid = create_sample_survey(db, survey_id="FIELD-001", is_simulated=False)
        assert db.get_survey(sid)["is_simulated"] == 0
        assert db.fetch_raw_df(sid)["is_simulated"].eq(0).all()
        assert db.list_station_marks(sid)[0]["is_simulated"] == 0
