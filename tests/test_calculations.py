from __future__ import annotations

import math

import pandas as pd
import pytest

from acssls import calculations as calc
from acssls import config


class TestSpeedOfSound:
    def test_reference_temperature(self):
        assert calc.speed_of_sound_mps(20.0) == pytest.approx(343.42)

    def test_zero_and_cold(self):
        assert calc.speed_of_sound_mps(0.0) == pytest.approx(331.3)
        assert calc.speed_of_sound_mps(-10.0) == pytest.approx(325.24)


class TestTofDistance:
    def test_mm_to_m_and_offset(self):
        cal = calc.Calibration(tof_scale=1.0, tof_offset_m=0.0)
        assert calc.tof_corrected_distance_m(850.0, cal) == pytest.approx(0.85)

    def test_scale_and_offset(self):
        # reference = 0.5 m at measured 0.98 m, reference = 1.0 m at measured 1.98 m
        scale, offset = calc.two_point_calibration(0.5, 0.98, 1.0, 1.98)
        assert scale == pytest.approx(0.5)
        assert offset == pytest.approx(0.01)
        cal = calc.Calibration(tof_scale=scale, tof_offset_m=offset)
        assert calc.tof_corrected_distance_m(980.0, cal) == pytest.approx(0.5)
        assert calc.tof_corrected_distance_m(1980.0, cal) == pytest.approx(1.0)

    def test_none_and_non_finite(self):
        cal = calc.Calibration()
        assert calc.tof_corrected_distance_m(None, cal) is None
        assert calc.tof_corrected_distance_m(float("nan"), cal) is None
        assert calc.tof_corrected_distance_m(float("inf"), cal) is None


class TestUltrasonicDistance:
    def test_round_trip_document_example(self):
        # 5000 us at 20 C -> 5000e-6 * 343.42 / 2 = 0.85855 m
        assert calc.ultrasonic_round_trip_distance_m(5000.0, 20.0) == pytest.approx(0.85855, abs=1e-6)

    def test_temperature_dependence(self):
        warm = calc.ultrasonic_round_trip_distance_m(5000.0, 30.0)
        cold = calc.ultrasonic_round_trip_distance_m(5000.0, 10.0)
        assert warm > cold

    def test_offset_applied(self):
        cal = calc.Calibration(ultrasonic_offset_m=-0.008)
        raw = calc.ultrasonic_round_trip_distance_m(5000.0, 20.0)
        assert calc.ultrasonic_corrected_distance_m(raw, cal) == pytest.approx(raw - 0.008)

    def test_invalid_inputs(self):
        assert calc.ultrasonic_round_trip_distance_m(None, 20.0) is None
        assert calc.ultrasonic_corrected_distance_m(None, calc.Calibration()) is None
        assert calc.ultrasonic_corrected_distance_m(float("nan"), calc.Calibration()) is None


class TestAccelerometerTilt:
    def test_level_reading(self):
        pitch, roll = calc.accelerometer_tilt_deg(0.0, 0.0, 1.0)
        assert pitch == pytest.approx(0.0, abs=1e-9)
        assert roll == pytest.approx(0.0, abs=1e-9)

    def test_documented_example(self):
        # ax=0.08, ay=0.05, az=0.995 -> pitch -4.59 deg, roll +2.88 deg (docs/calibration.md)
        pitch, roll = calc.accelerometer_tilt_deg(0.08, 0.05, 0.995)
        assert pitch == pytest.approx(-4.59, abs=0.02)
        assert roll == pytest.approx(2.88, abs=0.02)

    def test_sign_conventions(self):
        # nose-up (negative ax) gives positive pitch; right-side-down (ay > 0, az > 0) gives positive roll
        pitch, _ = calc.accelerometer_tilt_deg(-0.1, 0.0, 0.995)
        assert pitch > 0
        _, roll = calc.accelerometer_tilt_deg(0.0, 0.1, 0.995)
        assert roll > 0

    def test_zero_vector_and_nan(self):
        assert calc.accelerometer_tilt_deg(0.0, 0.0, 0.0) == (0.0, 0.0)
        p, r = calc.accelerometer_tilt_deg(float("nan"), 0.0, 1.0)
        assert math.isnan(p) and math.isnan(r)


class TestComplementaryFilter:
    def test_documented_example(self):
        # prev 2.0 deg, gyro Y 1.5 deg/s, dt 0.1 s, accel 2.5 deg, alpha 0.98 -> 2.157 deg
        pitch, _ = calc.complementary_filter_step(2.0, 0.0, 2.5, 0.0, 0.0, 1.5, 0.1, alpha=0.98)
        assert pitch == pytest.approx(2.157, abs=1e-3)

    def test_pitch_uses_gyro_y_and_roll_uses_gyro_x(self):
        pitch, roll = calc.complementary_filter_step(
            10.0, 5.0, 10.0, 5.0, gyro_x_dps=20.0, gyro_y_dps=-15.0, dt_s=1.0, alpha=1.0
        )
        assert pitch == pytest.approx(-5.0)
        assert roll == pytest.approx(25.0)

    def test_alpha_one_trusts_gyro_alpha_zero_trusts_accel(self):
        pitch_gyro, _ = calc.complementary_filter_step(0.0, 0.0, 99.0, 0.0, 0.0, 1.0, 1.0, alpha=1.0)
        assert pitch_gyro == pytest.approx(1.0)
        pitch_acc, _ = calc.complementary_filter_step(0.0, 0.0, 7.5, 0.0, 0.0, 1.0, 1.0, alpha=0.0)
        assert pitch_acc == pytest.approx(7.5)

    def test_alpha_and_dt_are_clamped(self):
        pitch, _ = calc.complementary_filter_step(0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 100.0, alpha=5.0)
        assert pitch == pytest.approx(10.0)  # alpha clamped to 1, dt clamped to 10 s
        pitch, _ = calc.complementary_filter_step(0.0, 0.0, 3.0, 0.0, 0.0, -1.0, -5.0, alpha=-1.0)
        assert pitch == pytest.approx(3.0)  # alpha clamped to 0, negative dt clamped to 0


class TestTiltCorrectionAndDisagreement:
    def test_mounting_offsets_added(self):
        cal = calc.Calibration(mounting_pitch_offset_deg=0.5, mounting_roll_offset_deg=-0.25)
        p, r = calc.effective_mounting_angles_deg(2.0, 1.0, cal)
        assert p == pytest.approx(2.5)
        assert r == pytest.approx(0.75)

    def test_vertical_distance_documented_example(self):
        dv = calc.tilt_corrected_vertical_distance_m(0.85, 5.0, 3.0)
        assert dv == pytest.approx(0.85 * math.cos(math.radians(5.0)) * math.cos(math.radians(3.0)))
        assert dv == pytest.approx(0.845605, abs=1e-5)

    def test_vertical_distance_zero_tilt_is_identity(self):
        assert calc.tilt_corrected_vertical_distance_m(0.85, 0.0, 0.0) == pytest.approx(0.85)

    def test_vertical_distance_invalid_inputs(self):
        assert calc.tilt_corrected_vertical_distance_m(None, 0.0, 0.0) is None
        assert calc.tilt_corrected_vertical_distance_m(0.85, None, 0.0) is None
        assert calc.tilt_corrected_vertical_distance_m(0.85, 0.0, float("nan")) is None

    def test_disagreement_values(self):
        out = calc.sensor_disagreement(0.8505, 0.85905)
        assert out["difference_m"] == pytest.approx(0.00855, abs=1e-6)
        assert out["abs_difference_m"] == pytest.approx(0.00855, abs=1e-6)
        assert out["percent_difference"] == pytest.approx(1.0053, abs=0.01)
        assert out["abs_percent_difference"] == pytest.approx(1.0053, abs=0.01)

    def test_disagreement_sign_follows_ultrasonic_minus_tof(self):
        out = calc.sensor_disagreement(0.90, 0.80)
        assert out["difference_m"] < 0
        assert out["abs_difference_m"] == pytest.approx(0.10)

    def test_disagreement_zero_denominator_protection(self):
        out = calc.sensor_disagreement(0.0, 0.05)
        assert out["difference_m"] == pytest.approx(0.05)
        assert out["percent_difference"] is None
        assert out["abs_percent_difference"] is None

    def test_disagreement_missing_inputs(self):
        out = calc.sensor_disagreement(None, 0.8)
        assert all(v is None for v in out.values())
        out = calc.sensor_disagreement(0.8, float("inf"))
        assert all(v is None for v in out.values())


class TestGroundElevationAndRelativeClearance:
    def test_ground_elevation_subtracts_vertical_distance(self):
        assert calc.ground_elevation_m(1.20, 0.85) == pytest.approx(0.35)

    def test_relative_clearance_is_median_centred(self):
        s = pd.Series([0.80, 0.90, 1.00])
        out = calc.relative_clearance_variation_m(s)
        assert list(out) == pytest.approx([-0.10, 0.0, 0.10])

    def test_relative_clearance_all_nan(self):
        out = calc.relative_clearance_variation_m(pd.Series([float("nan"), float("nan")]))
        assert out.isna().all()


class TestCalibrationHelpers:
    def test_two_point_calibration(self):
        scale, offset = calc.two_point_calibration(0.50, 0.49, 1.00, 0.99)
        assert scale == pytest.approx(0.5 / 0.5)
        assert offset == pytest.approx(0.01)
        assert scale * 0.49 + offset == pytest.approx(0.50)
        assert scale * 0.99 + offset == pytest.approx(1.00)

    def test_two_point_rejects_identical_measurements(self):
        with pytest.raises(ValueError):
            calc.two_point_calibration(0.5, 0.80, 1.0, 0.80)

    def test_two_point_rejects_non_finite(self):
        with pytest.raises(ValueError):
            calc.two_point_calibration(float("nan"), 0.5, 1.0, 1.0)

    def test_single_point_offset(self):
        assert calc.single_point_offset(0.850, 0.858) == pytest.approx(-0.008)

    def test_estimate_mpu_bias(self):
        frame = pd.DataFrame(
            {
                "accel_x_g": [0.010, 0.020, 0.030],
                "accel_y_g": [-0.020, -0.020, -0.020],
                "accel_z_g": [1.010, 1.010, 1.010],
                "gyro_x_dps": [0.3, 0.3, 0.3],
                "gyro_y_dps": [-0.2, -0.2, -0.2],
                "gyro_z_dps": [0.1, 0.1, 0.1],
            }
        )
        bias = calc.estimate_mpu_bias(frame)
        assert bias["accel_bias_x_g"] == pytest.approx(0.02)
        assert bias["accel_bias_y_g"] == pytest.approx(-0.02)
        assert bias["accel_bias_z_g"] == pytest.approx(0.01)
        assert bias["gyro_bias_x_dps"] == pytest.approx(0.3)
        assert bias["gyro_bias_y_dps"] == pytest.approx(-0.2)
        assert bias["gyro_bias_z_dps"] == pytest.approx(0.1)

    def test_estimate_mpu_bias_errors(self):
        with pytest.raises(ValueError):
            calc.estimate_mpu_bias(pd.DataFrame())
        with pytest.raises(ValueError):
            calc.estimate_mpu_bias(pd.DataFrame({"accel_x_g": [0.1]}))
        frame = pd.DataFrame(
            {
                "accel_x_g": [float("nan")],
                "accel_y_g": [0.0],
                "accel_z_g": [1.0],
                "gyro_x_dps": [0.0],
                "gyro_y_dps": [0.0],
                "gyro_z_dps": [0.0],
            }
        )
        with pytest.raises(ValueError):
            calc.estimate_mpu_bias(frame)


class TestStationInterpolation:
    MARKS = [(0, 0.0), (10, 2.0), (20, 4.0)]

    def test_linear_interpolation(self):
        assert calc.interpolate_station(5, self.MARKS) == pytest.approx(1.0)
        assert calc.interpolate_station(15, self.MARKS) == pytest.approx(3.0)

    def test_exact_marks(self):
        assert calc.interpolate_station(0, self.MARKS) == pytest.approx(0.0)
        assert calc.interpolate_station(20, self.MARKS) == pytest.approx(4.0)

    def test_no_extrapolation_outside_range(self):
        assert calc.interpolate_station(-1, self.MARKS) is None
        assert calc.interpolate_station(21, self.MARKS) is None

    def test_empty_marks(self):
        assert calc.interpolate_station(5, []) is None

    def test_single_mark_only_exact_sequence(self):
        assert calc.interpolate_station(7, [(7, 1.5)]) == pytest.approx(1.5)
        assert calc.interpolate_station(8, [(7, 1.5)]) is None

    def test_unsorted_marks_are_ordered(self):
        assert calc.interpolate_station(5, [(20, 4.0), (0, 0.0), (10, 2.0)]) == pytest.approx(1.0)

    def test_assign_manual_stations_vectorised(self):
        seqs = pd.Series([-1, 0, 5, 10, 15, 20, 25])
        out = calc.assign_manual_stations(seqs, self.MARKS)
        assert math.isnan(out.iloc[0])
        assert out.iloc[1] == pytest.approx(0.0)
        assert out.iloc[2] == pytest.approx(1.0)
        assert out.iloc[3] == pytest.approx(2.0)
        assert out.iloc[4] == pytest.approx(3.0)
        assert out.iloc[5] == pytest.approx(4.0)
        assert math.isnan(out.iloc[6])
        assert list(out.index) == list(seqs.index)

    def test_assign_manual_stations_without_marks(self):
        seqs = pd.Series([0, 1, 2])
        out = calc.assign_manual_stations(seqs, [])
        assert out.isna().all()

    def test_assign_manual_stations_single_mark(self):
        seqs = pd.Series([0, 7, 8])
        out = calc.assign_manual_stations(seqs, [(7, 1.5)])
        assert math.isnan(out.iloc[0])
        assert out.iloc[1] == pytest.approx(1.5)
        assert math.isnan(out.iloc[2])


class TestCalibrationDataclass:
    def test_field_names_excludes_metadata(self):
        names = calc.Calibration.field_names()
        assert "tof_scale" in names
        assert "complementary_alpha" in names
        assert "id" not in names
        assert "created_at" not in names
        assert "is_active" not in names

    def test_defaults(self):
        c = calc.Calibration()
        assert c.tof_scale == 1.0
        assert c.complementary_alpha == config.DEFAULT_COMPLEMENTARY_ALPHA
        assert c.reference_temperature_c == config.DEFAULT_TEMPERATURE_C

    def test_roundtrip_from_row(self):
        c = calc.Calibration(name="Bench", tof_scale=0.99, tof_offset_m=0.01, tof_mounting="Downward")
        row = c.to_dict()
        row["id"] = 3
        back = calc.Calibration.from_row(row)
        assert back.id == 3
        assert back.name == "Bench"
        assert back.tof_scale == pytest.approx(0.99)
        assert back.is_active is True

    def test_from_row_tolerates_blank_numbers(self):
        back = calc.Calibration.from_row({"id": 1, "name": "X", "tof_scale": None, "ultrasonic_offset_m": ""})
        assert back.tof_scale == 1.0
        assert back.ultrasonic_offset_m == 0.0
