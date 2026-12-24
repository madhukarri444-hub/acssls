from __future__ import annotations

import copy
import json

import pytest

from acssls.telemetry import (
    SCHEMA_VERSION,
    TelemetryPacket,
    TelemetryValidationError,
    packet_to_json,
    parse_telemetry,
)


def valid_payload() -> dict:
    return {
        "schema_version": 1,
        "survey_id": "ACSSLS_001",
        "device_id": "ROVER_01",
        "sequence": 105,
        "timestamp_ms": 1786800000000,
        "tof400f": {"distance_mm": 850, "status": "valid"},
        "ultrasonic": {"distance_cm": 85.8, "echo_time_us": 5000, "status": "valid"},
        "mpu6050": {
            "accel_x_g": 0.02,
            "accel_y_g": 0.01,
            "accel_z_g": 1.00,
            "gyro_x_dps": 0.5,
            "gyro_y_dps": 0.2,
            "gyro_z_dps": 0.1,
            "pitch_deg": 2.5,
            "roll_deg": 0.8,
        },
        "station_m": None,
    }


def _errors(payload) -> list[str]:
    with pytest.raises(TelemetryValidationError) as excinfo:
        parse_telemetry(payload)
    return excinfo.value.errors


class TestValidTelemetry:
    def test_parse_mapping(self):
        packet = parse_telemetry(valid_payload())
        assert isinstance(packet, TelemetryPacket)
        assert packet.schema_version == SCHEMA_VERSION
        assert packet.survey_id == "ACSSLS_001"
        assert packet.device_id == "ROVER_01"
        assert packet.sequence == 105
        assert packet.timestamp_ms == 1786800000000
        assert packet.tof_distance_mm == pytest.approx(850.0)
        assert packet.tof_status == "valid"
        assert packet.ultrasonic_distance_cm == pytest.approx(85.8)
        assert packet.ultrasonic_echo_time_us == pytest.approx(5000.0)
        assert packet.ultrasonic_status == "valid"
        assert packet.accel_z_g == pytest.approx(1.0)
        assert packet.gyro_x_dps == pytest.approx(0.5)
        assert packet.pitch_deg == pytest.approx(2.5)
        assert packet.roll_deg == pytest.approx(0.8)
        assert packet.station_m is None

    def test_parse_json_string_and_bytes(self):
        text = json.dumps(valid_payload())
        from_str = parse_telemetry(text)
        from_bytes = parse_telemetry(text.encode("utf-8"))
        assert from_str == from_bytes

    def test_payload_roundtrip(self):
        packet = parse_telemetry(valid_payload())
        payload = packet.to_payload()
        assert payload["tof400f"] == {"distance_mm": 850.0, "status": "valid"}
        assert payload["ultrasonic"]["echo_time_us"] == pytest.approx(5000.0)
        assert payload["mpu6050"]["pitch_deg"] == pytest.approx(2.5)
        assert parse_telemetry(payload) == packet

    def test_packet_to_json_is_compact_and_parseable(self):
        packet = parse_telemetry(valid_payload())
        text = packet_to_json(packet)
        assert " " not in text
        assert parse_telemetry(text) == packet

    def test_optional_distance_null_with_non_valid_status(self):
        payload = valid_payload()
        payload["tof400f"] = {"distance_mm": None, "status": "timeout"}
        payload["ultrasonic"] = {"distance_cm": None, "echo_time_us": None, "status": "out_of_range"}
        packet = parse_telemetry(payload)
        assert packet.tof_distance_mm is None
        assert packet.tof_status == "timeout"
        assert packet.ultrasonic_distance_cm is None
        assert packet.ultrasonic_echo_time_us is None

    def test_status_is_normalised(self):
        payload = valid_payload()
        payload["tof400f"]["status"] = " VALID "
        assert parse_telemetry(payload).tof_status == "valid"

    def test_pitch_roll_optional(self):
        payload = valid_payload()
        del payload["mpu6050"]["pitch_deg"]
        del payload["mpu6050"]["roll_deg"]
        packet = parse_telemetry(payload)
        assert packet.pitch_deg is None and packet.roll_deg is None

    def test_station_m_optional_number(self):
        payload = valid_payload()
        payload["station_m"] = 2.5
        assert parse_telemetry(payload).station_m == pytest.approx(2.5)

    def test_from_raw_row(self):
        row = {
            "survey_id": "S1",
            "device_id": "D1",
            "sequence_no": 4,
            "timestamp_ms": 1000,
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
            "firmware_pitch_deg": 1.5,
            "firmware_roll_deg": -0.5,
            "station_m": None,
        }
        packet = TelemetryPacket.from_raw_row(row)
        assert packet.sequence == 4
        assert packet.pitch_deg == pytest.approx(1.5)
        assert packet.roll_deg == pytest.approx(-0.5)


class TestInvalidTelemetry:
    def test_malformed_json(self):
        errors = _errors("{not json")
        assert any("not valid JSON" in e for e in errors)

    def test_non_object_json(self):
        assert any("must be a JSON object" in e for e in _errors("[1, 2, 3]"))

    def test_non_utf8_bytes(self):
        errors = _errors(b"\xff\xfe\x00")
        assert any("valid UTF-8" in e for e in errors)

    def test_wrong_schema_version(self):
        payload = valid_payload()
        payload["schema_version"] = 2
        assert any("schema_version" in e for e in _errors(payload))

    @pytest.mark.parametrize("field", ["survey_id", "device_id"])
    def test_missing_ids(self, field):
        payload = valid_payload()
        del payload[field]
        assert any(field in e for e in _errors(payload))

    @pytest.mark.parametrize("bad", [-1, 1.5, True, "5", None])
    def test_bad_sequence(self, bad):
        payload = valid_payload()
        payload["sequence"] = bad
        assert any("sequence" in e for e in _errors(payload))

    @pytest.mark.parametrize("bad", [-1, 1.5, "100", None])
    def test_bad_timestamp(self, bad):
        payload = valid_payload()
        payload["timestamp_ms"] = bad
        assert any("timestamp_ms" in e for e in _errors(payload))

    @pytest.mark.parametrize("section", ["tof400f", "ultrasonic", "mpu6050"])
    def test_missing_sensor_section(self, section):
        payload = valid_payload()
        del payload[section]
        assert any(section in e for e in _errors(payload))

    def test_missing_mpu_field(self):
        payload = valid_payload()
        del payload["mpu6050"]["accel_z_g"]
        errors = _errors(payload)
        assert any("mpu6050.accel_z_g" in e for e in errors)

    def test_non_numeric_mpu_field(self):
        payload = valid_payload()
        payload["mpu6050"]["gyro_y_dps"] = "fast"
        errors = _errors(payload)
        assert any("mpu6050.gyro_y_dps" in e for e in errors)

    def test_non_finite_value(self):
        payload = valid_payload()
        payload["tof400f"]["distance_mm"] = float("nan")
        errors = _errors(payload)
        assert any("tof400f.distance_mm" in e for e in errors)

    @pytest.mark.parametrize("status", ["", "good", 5, None])
    def test_bad_status(self, status):
        payload = valid_payload()
        payload["tof400f"]["status"] = status
        # None falls back to the shared "required" path
        errors = _errors(payload)
        assert any("tof400f" in e for e in errors)

    def test_multiple_errors_reported_together(self):
        payload = valid_payload()
        payload["schema_version"] = 99
        payload["mpu6050"]["accel_x_g"] = "x"
        payload["tof400f"]["status"] = "nonsense"
        errors = _errors(payload)
        assert len(errors) >= 3

    def test_error_keeps_raw_payload(self):
        payload = valid_payload()
        payload["schema_version"] = 7
        with pytest.raises(TelemetryValidationError) as excinfo:
            parse_telemetry(payload)
        assert excinfo.value.raw == payload
        assert copy.deepcopy(payload) == excinfo.value.raw
