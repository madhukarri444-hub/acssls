# ACSSLS Phase 1 — Architecture, Data Flow and Calculations

![ACSSLS Phase 1 system architecture](architecture_diagram.svg)

## 1. Purpose and scope

ACSSLS (Automated Cable Sag and Span-Level Surveying System) Phase 1 is a rover-mounted sensing and
analysis system that records **ground clearance beneath the rover** during a span walk and turns the
data into calibrated distances, tilt-corrected vertical clearance, quality reports and downloadable
datasets.

The Phase 1 rover uses **exactly three sensors**:

| Sensor | Mounting | Raw output | Role |
|---|---|---|---|
| TOF400F (VL53L1-based optical ToF) | downward-facing | distance in mm, status | primary ground distance |
| HC-SR04 ultrasonic | downward-facing | echo time in µs and/or distance in cm, status | secondary ground distance for cross-check |
| MPU6050 IMU | rover chassis | accelerometer (g) and gyroscope (°/s) | orientation (pitch/roll), tilt correction, vibration |

There is **no GPS, wheel encoder, temperature sensor or absolute positioning device**. Consequently the
system reports **relative ground clearance and relative ground profiles** only. It does not claim absolute
position, absolute elevation, cable sag or cable geometry, and manual station values are operator-measured
inputs, not automatic sensor measurements.

## 2. Technology stack

* **Rover:** ESP32 firmware (`esp32/acssls_rover_esp32.ino`) publishing JSON over Wi-Fi/MQTT.
* **Broker:** Mosquitto on the Raspberry Pi 4 (local LAN, internet not required).
* **Backend:** Python 3.11+ on Raspberry Pi 4: Paho MQTT, SQLite (WAL), Pandas, NumPy.
* **Console:** Streamlit (9 pages) with Plotly charts.
* **Reports:** ReportLab PDF (native vector drawings, no browser/cloud dependency) plus CSV/JSONL exports.

## 3. End-to-end data flow

```mermaid
flowchart LR
    S1[TOF400F<br/>downward optical] --> ESP[ESP32<br/>read + timestamp + pack JSON]
    S2[HC-SR04<br/>downward ultrasonic] --> ESP
    S3[MPU6050<br/>accel + gyro] --> ESP
    ESP -->|Wi-Fi| MQ[Mosquitto MQTT broker<br/>acssls/v1/rover/telemetry]
    MQ --> BR[MQTT bridge / ingest<br/>schema validation, duplicates, gaps]
    BR --> RAW[(raw_sensor_readings<br/>verbatim JSON preserved)]
    RAW --> PROC[Processing pipeline<br/>calibration, tilt, complementary filter, flags]
    CAL[(calibration_records<br/>versioned)] --> PROC
    PROC --> PD[(processed_readings<br/>calibration_id, quality_flags)]
    RAW --> DB[(SQLite acssls.db)]
    PD --> DB
    DB --> ST[Streamlit survey console<br/>9 pages, Plotly charts]
    DB --> RP[ReportLab PDF + CSV/JSONL exports]
    ST --> RP
```

1. The ESP32 samples all three sensors every ~100 ms, increments a sequence counter, timestamps the
   packet, and publishes a `schema_version = 1` JSON packet to `acssls/v1/rover/telemetry` (QoS 1).
2. The **MQTT bridge** (`acssls.mqtt_client.MqttBridge`, notebook page "Survey Management" or headless
   `python -m acssls.mqtt_bridge`) receives the packet and calls the **ingest** service.
3. **Ingest** (`acssls/ingest.py`) validates and parses the payload (`acssls/telemetry.py`). Malformed
   packets are rejected and logged as `telemetry_rejected` events. Unknown surveys are rejected. Duplicate
   `(survey_id, device_id, sequence)` packets are ignored and logged. Sequence gaps, out-of-order packets
   and non-monotonic timestamps are accepted but flagged.
4. The **raw packet** is written verbatim to `raw_sensor_readings` (including `raw_json`) and is never
   modified afterwards.
5. **Processing** (`acssls/processing.py`) computes calibrated distances, tilt-corrected vertical
   distances, complementary-filter orientation, sensor disagreement and quality flags, and writes a
   separate row to `processed_readings` referencing the calibration id used. Outliers are flagged with a
   rolling Hampel/MAD rule; values are never silently replaced.
6. **Analytics** (`acssls/analytics.py`) derives quality metrics, statistics, vibration indicators,
   display-only smoothing and repeatability comparisons.
7. The **Streamlit console** reads from SQLite on every interaction; a live view fragment auto-refreshes
   while data are streaming. **Reports** builds a PDF (with charts) and CSV exports on demand.
8. **Reprocessing** deletes only the derived `processed_readings` of a survey and replays the preserved raw
   packets with a chosen calibration record, restarting filter state and recomputing flags and stations.

## 4. Module map

| Path | Responsibility |
|---|---|
| `app.py` | Streamlit entry point, sidebar navigation, active-survey selector, runtime status, error boundary |
| `acssls/config.py` | Constants, env configuration, sensor limits, thresholds, flags, page names, disclaimer |
| `acssls/schema.sql` | SQLite schema (7 tables + indexes), executed by `Database.init()` |
| `acssls/calculations.py` | Pure calculation functions and `Calibration` dataclass (unit-testable) |
| `acssls/telemetry.py` | MQTT JSON contract parsing/validation/serialisation |
| `acssls/processing.py` | Raw packet → processed row; complementary filter state; outlier flagging |
| `acssls/analytics.py` | Quality summary, flag counts, statistics, smoothing, vibration, flagged rows, progress |
| `acssls/database.py` | SQLite repository, ingest storage, station marks, outlier refresh, reprocessing |
| `acssls/ingest.py` | Transactional packet ingestion with duplicate/gap/order checks and event logging |
| `acssls/mqtt_client.py` / `acssls/mqtt_bridge.py` | Paho MQTT bridge (subscribe telemetry/status, publish commands) and CLI |
| `acssls/simulator.py` | Calibration-aware deterministic synthetic packet generator with injected faults |
| `acssls/sample_data.py` | Idempotent creation of SIMULATED sample surveys and simulated station marks |
| `acssls/runtime.py` | Background simulated live feed and shared MQTT bridge singleton for Streamlit |
| `acssls/charts.py` | Plotly figure builders with consistent dark industrial theme |
| `acssls/reporting.py` | PDF builder (ReportLab) and CSV/JSONL export helpers |
| `acssls/ui/*.py` | Shared styles/components and the 9 page renderers |
| `scripts/init_db.py` | Database initialization CLI |
| `scripts/generate_sample_data.py` | Generates SIMULATED sample surveys and exports sample CSV/PDF/JSONL files |
| `esp32/acssls_rover_esp32.ino` | Reference ESP32 firmware (Wi-Fi + MQTT + three sensors) |
| `docs/` | Architecture, MQTT specification, calibration guide, deployment guide |
| `tests/` | Pytest suite (calculations, telemetry, database, ingest, simulator, reports, app smoke) |

## 5. Database schema

SQLite file enabled with WAL mode; every repository call uses a short-lived connection so the Streamlit
server and MQTT thread never share a connection.

| Table | Key columns | Notes |
|---|---|---|
| `calibration_records` | `id`, `name`, `created_at`, `is_active`, `tof_scale`, `tof_offset_m`, `ultrasonic_offset_m`, `accel_bias_{x,y,z}_g`, `gyro_bias_{x,y,z}_dps`, `mounting_pitch_offset_deg`, `mounting_roll_offset_deg`, `sensor_separation_m`, `reference_temperature_c`, `complementary_alpha`, `tof_mounting`, `ultrasonic_mounting`, `notes` | Seeded with an uncalibrated default; created records are never edited, only added/activated |
| `surveys` | `survey_id` (unique), `location`, `operator_id`, `notes`, `span_length_m`, `start_station_m`, `end_station_m`, `target_sampling_interval_s`, `reference_sensor_height_m`, `tof_mounting`, `ultrasonic_mounting`, `reference_temperature_c`, `calibration_id`, `status` (`planned`/`running`/`paused`/`completed`), `is_simulated`, timestamps | Status transitions are validated (`planned→running`, `running↔paused`, `running/paused→completed`) |
| `raw_sensor_readings` | `id`, `survey_id`, `device_id`, `sequence_no`, `timestamp_ms`, `received_at`, TOF/US/MPU raw fields, `firmware_pitch_deg`, `firmware_roll_deg`, `station_m`, `raw_json`, `is_simulated`; unique `(survey_id, device_id, sequence_no)` | Permanent, verbatim; never updated |
| `processed_readings` | `raw_id` (unique FK), `survey_id`, `device_id`, `sequence_no`, `timestamp_ms`, `time_s`, `station_m`, `tof_corrected_m`, `ultrasonic_raw_m`, `ultrasonic_corrected_m`, `tilt_tof_m`, `tilt_ultrasonic_m`, `sensor_diff_m`, `sensor_abs_diff_m`, `sensor_pct_diff`, `pitch_deg`, `roll_deg`, `pitch_acc_deg`, `roll_acc_deg`, accel/gyro corrected values, `accel_magnitude_g`, `is_valid`, `is_outlier`, `quality_flags` (JSON list), `calibration_id`, `processed_at`, `is_simulated` | Derived; can be rebuilt from raw |
| `station_marks` | `id`, `survey_id`, `sequence_no`, `station_m`, `note`, `is_simulated`, `recorded_at`; unique `(survey_id, sequence_no)` | Operator-measured manual stations |
| `system_events` | `id`, `timestamp`, `event_type`, `severity` (`info`/`warning`/`error`), `source`, `survey_id`, `message`, `details` (JSON) | Audit trail for the app, bridge, ingest and simulator |

`fetch_processed_df` overlays manual station marks onto packets whose telemetry `station_m` is null using
linear interpolation **between** marks and adds a `station_source` column. Values outside the marked range
are left blank (no extrapolation).

## 6. Page layout

| # | Page | Main content |
|---|---|---|
| 1 | Home Dashboard | Survey badges, SIMULATED notice, live KPI cards (TOF, HC-SR04, pitch/roll, vertical clearance, disagreement, quality score), sensor/MQTT/simulation status tiles, survey configuration, progress, quality summary, recent events, architecture diagram |
| 2 | Live Sensor Monitoring | Auto-refreshing live fragment, simulated feed controls, latest raw packets, recent distance/orientation/acceleration/gyro charts, freshness tiles |
| 3 | Distance Sensor Analysis | TOF400F vs HC-SR04 corrected distances, signed/absolute/percentage disagreement charts, statistical summary, flagged distance packets |
| 4 | IMU Monitoring | Bias-corrected acceleration and angular rate, complementary-filtered orientation, accelerometer-only vs fused pitch, vibration residual, vibration metrics, IMU statistics |
| 5 | Ground-Clearance Analysis | Tilt-corrected vertical clearance (TOF and ultrasonic), tilt-correction comparison, variation relative to median, conditional relative ground-height profile `Zg = Zs − Dv`, manual station mark table |
| 6 | Calibration | Active calibration summary, TOF two-point calculator, ultrasonic single-point offset, MPU6050 bias estimator, new calibration form, history, activation, survey reprocessing |
| 7 | Data Analysis | Quality score and timeline, flag counts, flagged packets table, display-only median/average filter with outlier masking, consolidated statistics, cross-survey repeatability comparison |
| 8 | Survey Management | Survey sessions table, active-survey selector, lifecycle controls, manual station mark add/delete, survey creation form, simulated data tools, MQTT listener controls and advisory command publishing |
| 9 | Reports | Summary cards, PDF report download, raw/processed/events CSV downloads, survey/calibration/report previews, chart previews, events table |

## 7. Calculations and sign conventions

### 7.1 TOF400F calibration
`D_TOF,c [m] = (D_measured [mm] / 1000) × tof_scale + tof_offset_m`

`tof_scale` and `tof_offset_m` come from a two-point calibration:
`scale = (ref2 − ref1) / (meas2 − meas1)`, `offset = ref1 − scale × meas1`.

### 7.2 HC-SR04 distance
`v_s = 331.3 + 0.606 × T` [m/s], `T` = configured reference air temperature (default 20 °C).

`D_ultrasonic,raw [m] = echo_time_us × 10⁻⁶ × v_s / 2` if `echo_time_us` is present, otherwise
`distance_cm / 100`. Then `D_ultrasonic,c = D_ultrasonic,raw + ultrasonic_offset_m`.

The temperature is an **assumption recorded per calibration/survey** because Phase 1 has no temperature
sensor; the sound speed used is shown on the analysis pages and in the PDF report.

### 7.3 MPU6050 orientation
Bias-corrected values: `accel = raw − accel_bias`, `gyro = raw − gyro_bias`.

Accelerometer-only tilt: `pitch_acc = atan2(−a_x, sqrt(a_y² + a_z²))`,
`roll_acc = atan2(a_y, a_z)` (degrees).

Complementary filter (with `α = complementary_alpha`, default 0.98, pitch rate = gyro Y, roll rate =
gyro X, `Δt` clamped to 0–10 s, first packet initialised from accelerometer angles):

```
pitch_t = α (pitch_{t-1} + gyro_y Δt) + (1 − α) pitch_acc
roll_t  = α (roll_{t-1}  + gyro_x Δt) + (1 − α) roll_acc
```

The IMU is used **only** for orientation, tilt correction and vibration indication; it is never integrated
to estimate position or travelled distance.

### 7.4 Tilt-corrected vertical distance
Effective angles add the calibration mounting offsets:
`pitch_eff = pitch + mounting_pitch_offset_deg`, `roll_eff = roll + mounting_roll_offset_deg`.

`D_v = D_corrected × cos(pitch_eff) × cos(roll_eff)` applied separately to TOF400F and HC-SR04.
`D_v` is computed only when the corresponding calibrated distance is valid.

### 7.5 Sensor comparison
`E = D_ultrasonic,c − D_TOF,c`; absolute difference `|E|`; relative difference `% = 100 × E / D_TOF,c`.
When `|D_TOF,c| < 1e-6 m` the percentage is reported as undefined (`None` / `-`), never divided by zero.
`|E| > 30 mm` adds the warning flag `sensor_disagreement`.

### 7.6 Ground elevation / clearance
`Zg = Zs − Dv` is evaluated only when the operator records a reference sensor height `Zs`. Because `Zs`
is a manually entered constant, the result is labelled a **relative ground-height estimate**, not a
surveyed absolute elevation. Without `Zs`, only relative ground clearance is shown. Clearance variation
is expressed in millimetres relative to the survey median.

### 7.7 Manual stations and time base
`time_s` is elapsed time from the first packet's `timestamp_ms` (seconds, monotonic-clamped for the time
axis). Stations are operator marks; station values are linearly interpolated between marks by sequence
number and never extrapolated. Plot x-axes support elapsed time (always available) and station (only when
station values exist).

## 8. Quality flags

| Flag | Class | Meaning |
|---|---|---|
| `tof_missing`, `tof_invalid_status`, `tof_out_of_range` | invalidating | TOF reading absent, status not `valid`, or outside 10–4000 mm |
| `ultrasonic_missing`, `ultrasonic_invalid_status`, `ultrasonic_out_of_range` | invalidating | HC-SR04 reading absent, status not `valid`, or outside 2–400 cm |
| `mpu_out_of_range` | invalidating | accelerometer beyond ±16 g or gyro beyond ±2000 °/s |
| `sensor_disagreement` | warning | `|E|` exceeds 30 mm |
| `sequence_gap`, `out_of_order_packet`, `non_monotonic_timestamp` | warning | ordering/completeness anomalies detected at ingest |
| `outlier` | warning | rolling Hampel/MAD outlier on tilt-corrected distances (window 5, 3.5 MAD, 5 mm floor) |

A packet is `is_valid` only when all three sensors produced usable values. Invalid or missing values are
stored as `NULL` with flags; they are never fabricated, imputed or silently replaced. The quality score
is a heuristic: `100 × (0.60 × valid fraction + 0.25 × outlier-free fraction + 0.15 × completeness)`.

## 9. Integrity and safety measures

* Raw telemetry stored verbatim (`raw_json`) and never updated; processed data kept separately with a
  calibration id and timestamps, so any calibrated result can be traced and regenerated.
* All simulated surveys/readings are tagged `is_simulated` in the database, carry **SIMULATED** badges on
  every page, a SIMULATED banner in the PDF, and `_SIMULATED` filename markers on exports.
* The app never talks to rover actuators and never replaces the rover's own safety controls; MQTT
  commands published from the UI are advisory notifications only.
* Malformed, duplicate and unknown-survey packets are rejected with logged `system_events`; processing
  errors are isolated per packet.
* The MQTT bridge reconnects automatically (`reconnect_delay_set`) and does not crash when the broker is
  unavailable; the Streamlit app survives database contention via WAL and busy timeouts.

## 10. Known assumptions and limitations

* Air temperature is assumed constant per calibration/survey (no temperature sensor).
* Ultrasonic readings need a hard target near normal incidence; the wide beam can disagree with the narrow
  optical ToF spot on grass, slopes or obstacles — disagreement warnings mean "inspect", not "bad data".
* Accelerometer tilt is corrupted by dynamic acceleration; the complementary filter trades gyro drift
  against accelerometer noise.
* No encoder, GPS or surveyed absolute reference: no absolute position, absolute elevation, cable sag or
  cable geometry is computed.
* Mounting offsets and sensor separation are configuration values measured during installation.
