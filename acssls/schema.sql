-- ACSSLS Phase 1 SQLite schema
-- Raw telemetry is stored permanently; processed values are stored separately
-- and carry the calibration version used to produce them.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS calibration_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 0,
    tof_scale REAL NOT NULL DEFAULT 1.0,
    tof_offset_m REAL NOT NULL DEFAULT 0.0,
    ultrasonic_offset_m REAL NOT NULL DEFAULT 0.0,
    accel_bias_x_g REAL NOT NULL DEFAULT 0.0,
    accel_bias_y_g REAL NOT NULL DEFAULT 0.0,
    accel_bias_z_g REAL NOT NULL DEFAULT 0.0,
    gyro_bias_x_dps REAL NOT NULL DEFAULT 0.0,
    gyro_bias_y_dps REAL NOT NULL DEFAULT 0.0,
    gyro_bias_z_dps REAL NOT NULL DEFAULT 0.0,
    mounting_pitch_offset_deg REAL NOT NULL DEFAULT 0.0,
    mounting_roll_offset_deg REAL NOT NULL DEFAULT 0.0,
    sensor_separation_m REAL NOT NULL DEFAULT 0.0,
    reference_temperature_c REAL NOT NULL DEFAULT 20.0,
    complementary_alpha REAL NOT NULL DEFAULT 0.98,
    tof_mounting TEXT NOT NULL DEFAULT 'Downward',
    ultrasonic_mounting TEXT NOT NULL DEFAULT 'Downward',
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS surveys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    survey_id TEXT NOT NULL UNIQUE,
    location TEXT NOT NULL DEFAULT '',
    operator_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    span_length_m REAL NOT NULL DEFAULT 20.0,
    start_station_m REAL NOT NULL DEFAULT 0.0,
    end_station_m REAL NOT NULL DEFAULT 20.0,
    target_sampling_interval_s REAL NOT NULL DEFAULT 0.1,
    reference_sensor_height_m REAL,
    tof_mounting TEXT NOT NULL DEFAULT 'Downward',
    ultrasonic_mounting TEXT NOT NULL DEFAULT 'Downward',
    reference_temperature_c REAL NOT NULL DEFAULT 20.0,
    calibration_id INTEGER REFERENCES calibration_records(id),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'running', 'paused', 'completed')),
    is_simulated INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    ended_at TEXT
);

CREATE TABLE IF NOT EXISTS raw_sensor_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    survey_id TEXT NOT NULL REFERENCES surveys(survey_id),
    device_id TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    timestamp_ms INTEGER NOT NULL,
    received_at TEXT NOT NULL,
    tof_distance_mm REAL,
    tof_status TEXT,
    ultrasonic_distance_cm REAL,
    ultrasonic_echo_time_us REAL,
    ultrasonic_status TEXT,
    accel_x_g REAL,
    accel_y_g REAL,
    accel_z_g REAL,
    gyro_x_dps REAL,
    gyro_y_dps REAL,
    gyro_z_dps REAL,
    firmware_pitch_deg REAL,
    firmware_roll_deg REAL,
    station_m REAL,
    raw_json TEXT NOT NULL,
    is_simulated INTEGER NOT NULL DEFAULT 0,
    UNIQUE (survey_id, device_id, sequence_no)
);

CREATE INDEX IF NOT EXISTS idx_raw_survey_ts
    ON raw_sensor_readings (survey_id, timestamp_ms);

CREATE TABLE IF NOT EXISTS processed_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_id INTEGER NOT NULL UNIQUE REFERENCES raw_sensor_readings (id) ON DELETE CASCADE,
    survey_id TEXT NOT NULL REFERENCES surveys (survey_id),
    device_id TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    timestamp_ms INTEGER NOT NULL,
    time_s REAL NOT NULL,
    station_m REAL,
    tof_corrected_m REAL,
    ultrasonic_raw_m REAL,
    ultrasonic_corrected_m REAL,
    tilt_tof_m REAL,
    tilt_ultrasonic_m REAL,
    sensor_diff_m REAL,
    sensor_abs_diff_m REAL,
    sensor_pct_diff REAL,
    pitch_deg REAL,
    roll_deg REAL,
    pitch_acc_deg REAL,
    roll_acc_deg REAL,
    accel_x_g REAL,
    accel_y_g REAL,
    accel_z_g REAL,
    gyro_x_dps REAL,
    gyro_y_dps REAL,
    gyro_z_dps REAL,
    accel_magnitude_g REAL,
    is_valid INTEGER NOT NULL DEFAULT 0,
    is_outlier INTEGER NOT NULL DEFAULT 0,
    quality_flags TEXT NOT NULL DEFAULT '[]',
    calibration_id INTEGER REFERENCES calibration_records (id),
    processed_at TEXT NOT NULL,
    is_simulated INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_processed_survey_ts
    ON processed_readings (survey_id, timestamp_ms, sequence_no);

CREATE TABLE IF NOT EXISTS station_marks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    survey_id TEXT NOT NULL REFERENCES surveys (survey_id),
    sequence_no INTEGER NOT NULL,
    station_m REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    is_simulated INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL,
    UNIQUE (survey_id, sequence_no)
);

CREATE INDEX IF NOT EXISTS idx_station_marks_survey
    ON station_marks (survey_id, sequence_no);

CREATE TABLE IF NOT EXISTS system_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info' CHECK (severity IN ('info', 'warning', 'error')),
    source TEXT NOT NULL DEFAULT 'app',
    survey_id TEXT,
    message TEXT NOT NULL,
    details TEXT
);

CREATE INDEX IF NOT EXISTS idx_system_events_time
    ON system_events (timestamp DESC);
