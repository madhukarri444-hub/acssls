"""Central configuration for the ACSSLS Phase 1 web application.

All tunable engineering defaults live here so the UI, processing pipeline,
simulator and tests share one source of truth.
"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "ACSSLS"
APP_TITLE = "ACSSLS Survey Console"
APP_SUBTITLE = "Automated Cable Sag and Span-Level Surveying System - Phase 1"
APP_TAGLINE = "Ground-clearance, orientation and sensor-agreement survey console for the ESP32 rover"

BASE_DIR = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    return Path(os.environ.get("ACSSLS_DATA_DIR", str(BASE_DIR / "data")))


def db_path() -> Path:
    return Path(os.environ.get("ACSSLS_DB_PATH", str(data_dir() / "acssls.db")))


def sample_dir() -> Path:
    return data_dir() / "sample"


# --- MQTT -----------------------------------------------------------------
MQTT_HOST = os.environ.get("ACSSLS_MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("ACSSLS_MQTT_PORT", "1883"))
MQTT_KEEPALIVE_S = 60
MQTT_QOS = 1
MQTT_TOPIC_TELEMETRY = "acssls/v1/rover/telemetry"
MQTT_TOPIC_STATUS = "acssls/v1/rover/status"
MQTT_TOPIC_COMMANDS = "acssls/v1/survey/commands"
MQTT_TOPICS = (MQTT_TOPIC_TELEMETRY, MQTT_TOPIC_STATUS, MQTT_TOPIC_COMMANDS)

# --- Survey defaults ------------------------------------------------------
NOMINAL_SPAN_M = 20.0
DEFAULT_SAMPLING_INTERVAL_S = 0.1
DEFAULT_TEMPERATURE_C = 20.0
DEFAULT_COMPLEMENTARY_ALPHA = 0.98
DEFAULT_SPEED_OF_SOUND_MPS = 331.3 + 0.606 * DEFAULT_TEMPERATURE_C

# --- Sensor limits (used for validation / quality flags) ------------------
TOF_MIN_MM = 10.0
TOF_MAX_MM = 4000.0            # TOF400F / VL53L1 class long-range ceiling
ULTRASONIC_MIN_CM = 2.0
ULTRASONIC_MAX_CM = 400.0      # HC-SR04 datasheet range
ACCEL_FULL_SCALE_G = 16.0      # MPU6050 configured full scale
GYRO_FULL_SCALE_DPS = 2000.0   # MPU6050 configured full scale

# --- Quality thresholds ---------------------------------------------------
DISAGREEMENT_WARN_M = 0.030    # |ultrasonic - TOF| above 30 mm raises a warning
OUTLIER_WINDOW = 5
OUTLIER_MIN_PERIODS = 3
OUTLIER_THRESHOLD = 3.5        # Hampel-style MAD multiplier
OUTLIER_MAD_FLOOR_M = 0.005    # 5 mm floor so tiny noise is never flagged

SENSOR_OFFLINE_AFTER_S = 8.0   # live sensor considered offline after this age

# --- Survey lifecycle -----------------------------------------------------
SURVEY_STATUSES = ("planned", "running", "paused", "completed")
SURVEY_TRANSITIONS = {
    "planned": {"running"},
    "running": {"paused", "completed"},
    "paused": {"running", "completed"},
    "completed": set(),
}

# --- Pages ----------------------------------------------------------------
PAGES = [
    "Home Dashboard",
    "Live Sensor Monitoring",
    "Distance Sensor Analysis",
    "IMU Monitoring",
    "Ground-Clearance Analysis",
    "Calibration",
    "Data Analysis",
    "Survey Management",
    "Reports",
]

# --- Quality flag names ---------------------------------------------------
FLAG_TOF_MISSING = "tof_missing"
FLAG_TOF_INVALID_STATUS = "tof_invalid_status"
FLAG_TOF_OUT_OF_RANGE = "tof_out_of_range"
FLAG_U_MISSING = "ultrasonic_missing"
FLAG_U_INVALID_STATUS = "ultrasonic_invalid_status"
FLAG_U_OUT_OF_RANGE = "ultrasonic_out_of_range"
FLAG_MPU_OUT_OF_RANGE = "mpu_out_of_range"
FLAG_DISAGREEMENT = "sensor_disagreement"
FLAG_SEQUENCE_GAP = "sequence_gap"
FLAG_OUT_OF_ORDER = "out_of_order_packet"
FLAG_NON_MONOTONIC = "non_monotonic_timestamp"
FLAG_OUTLIER = "outlier"

WARNING_FLAGS = {
    FLAG_DISAGREEMENT,
    FLAG_SEQUENCE_GAP,
    FLAG_OUT_OF_ORDER,
    FLAG_NON_MONOTONIC,
    FLAG_OUTLIER,
}

FLAG_LABELS = {
    FLAG_TOF_MISSING: "TOF reading missing",
    FLAG_TOF_INVALID_STATUS: "TOF status not valid",
    FLAG_TOF_OUT_OF_RANGE: "TOF distance outside 10-4000 mm",
    FLAG_U_MISSING: "Ultrasonic reading missing",
    FLAG_U_INVALID_STATUS: "Ultrasonic status not valid",
    FLAG_U_OUT_OF_RANGE: "Ultrasonic distance outside 2-400 cm",
    FLAG_MPU_OUT_OF_RANGE: "MPU6050 reading outside full-scale range",
    FLAG_DISAGREEMENT: "TOF vs ultrasonic disagreement > 30 mm",
    FLAG_SEQUENCE_GAP: "Sequence gap before this packet",
    FLAG_OUT_OF_ORDER: "Packet arrived out of sequence order",
    FLAG_NON_MONOTONIC: "Timestamp older than previous packet",
    FLAG_OUTLIER: "Statistical outlier in tilt-corrected distance",
}

DISCLAIMER = (
    "Phase 1 limitation: the downward-facing TOF400F and HC-SR04 measure the ground below the rover, "
    "not the cable. There is no wheel encoder, GPS or absolute positioning sensor. Outputs are relative "
    "ground clearance and relative profiles; manual station positions are independently measured operator "
    "inputs, not automatic sensor measurements. Cable sag, cable geometry and absolute terrain elevation "
    "are not computed."
)


def ensure_dirs() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    sample_dir().mkdir(parents=True, exist_ok=True)
