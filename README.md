# ACSSLS Survey Console - Phase 1

**Automated Cable Sag and Span-Level Surveying System** - software console for the ESP32 rover.

Phase 1 covers a three-sensor payload - a downward-facing **TOF400F** optical time-of-flight
sensor, a downward-facing **HC-SR04** ultrasonic sensor and a chassis-mounted **MPU6050** IMU -
and produces ground-clearance, rover-orientation and sensor-agreement analysis over a local
Wi-Fi/LAN using MQTT, SQLite, Python and Streamlit.

> **Phase 1 limitation:** the sensors look at the ground *below the rover*, not at the cable.
> There is no wheel encoder, GPS or absolute-positioning sensor. All outputs are **relative**
> ground clearance and relative profiles. Manual station positions are independently measured
> operator inputs, not automatic sensor measurements. Cable sag, cable geometry and absolute
> terrain elevation are **not** computed. The application never replaces the rover's safety
> controls.

---

## 1. What is in this repository

| Path | Purpose |
| --- | --- |
| `app.py` | Streamlit entry point - sidebar navigation, active-survey selector, live service tiles |
| `acssls/calculations.py` | Pure engineering equations (TOF, HC-SR04, MPU6050 tilt, complementary filter, tilt correction, sensor comparison, calibration helpers, station interpolation) |
| `acssls/telemetry.py` | MQTT JSON contract v1: parsing and strict validation |
| `acssls/processing.py` | Per-packet processing, quality flags, complementary-filter state, Hampel/MAD outlier detection |
| `acssls/ingest.py` | Validation -> duplicate/gap detection -> verbatim raw storage -> processing -> event log |
| `acssls/database.py` | SQLite (WAL) persistence, calibration versioning, reprocessing from raw |
| `acssls/analytics.py` | Quality summary, vibration metrics, progress estimate, statistics |
| `acssls/simulator.py` | Deterministic SIMULATED telemetry generator with injectable faults |
| `acssls/sample_data.py` | Builds the two complete SIMULATED sample surveys |
| `acssls/mqtt_client.py`, `acssls/mqtt_bridge.py` | Paho MQTT listener (reconnect, QoS 1, rejected-packet logging) and status/command handling |
| `acssls/runtime.py` | Background simulated live feed and MQTT bridge lifecycle |
| `acssls/charts.py` | Plotly chart builders (dark theme) |
| `acssls/reporting.py` | PDF report (ReportLab), raw/processed/event CSV exports |
| `acssls/ui/` | One module per page (9 pages) + shared UI helpers |
| `scripts/init_db.py` | Create/upgrade the SQLite database and factory calibration |
| `scripts/generate_sample_data.py` | Populate the DB with SIMULATED surveys and export CSV/PDF/JSONL samples |
| `esp32/acssls_rover_esp32.ino` | Reference ESP32 sketch (Wi-Fi + MQTT + VL53L1X/TOF400F + HC-SR04 + MPU6050) |
| `docs/architecture.md` | Architecture, data flow, DB schema, page layout, calculations, flags |
| `docs/architecture_diagram.svg` | System architecture diagram (also embedded in the Home page) |
| `docs/mqtt_spec.md` | MQTT topics, telemetry/status/command payloads and backend handling rules |
| `docs/calibration.md` | Sign conventions, full equation list with worked examples, calibration procedures |
| `docs/deployment.md` | Raspberry Pi 4 deployment (Mosquitto, systemd, firewall), ESP32 wiring, field checklist |
| `data/sample/` | Ready-made SIMULATED exports (CSV, PDF, telemetry JSONL) |
| `tests/` | Automated tests: calculations, telemetry, database, ingest, simulator, reports, UI smoke |

---

## 2. Architecture and data flow

```
TOF400F / HC-SR04 / MPU6050
        -> ESP32 (sampling + JSON telemetry)
        -> Wi-Fi / LAN
        -> Mosquitto MQTT broker   topics: acssls/v1/rover/telemetry
                                           acssls/v1/rover/status
                                           acssls/v1/survey/commands
        -> Raspberry Pi 4 (Python backend: validation, raw storage, processing, SQLite)
        -> Streamlit console (9 pages, Plotly)
        -> PDF reports + CSV exports
```

1. **Validate** the JSON packet against schema v1 (`telemetry.parse_telemetry`). Malformed packets
   are rejected and logged as `telemetry_rejected` events.
2. **De-duplicate** on `(survey_id, device_id, sequence)`. At-least-once MQTT redelivery never
   overwrites or duplicates stored readings.
3. **Detect** sequence gaps, out-of-order packets and non-monotonic timestamps (warning flags).
4. **Store raw first**, verbatim JSON in `raw_sensor_readings.raw_json` (permanent record).
5. **Process separately** into `processed_readings` with the survey's calibration id: corrected
   distances, bias-corrected IMU, fused orientation, tilt-corrected vertical distance, sensor
   disagreement, quality flags. Invalid values are stored as NULL - never fabricated or replaced.
6. **Outliers** are flagged (rolling Hampel/MAD on tilt-corrected distances) and left untouched
   in the data.
7. **Reprocessing**: any survey can be recomputed from its raw readings with a different
   calibration without touching raw data.
8. **Analysis and reporting** read raw + processed data; PDFs and CSVs from SIMULATED surveys
   carry a SIMULATED marker in the banner and file name.

The full architecture, module map, DB schema and page layout are in
[`docs/architecture.md`](docs/architecture.md); the diagram is
[`docs/architecture_diagram.svg`](docs/architecture_diagram.svg).

---

## 3. Calculations (implemented in `acssls/calculations.py`)

All equations are deterministic, unit-tested and documented with worked examples in
[`docs/calibration.md`](docs/calibration.md).

| Quantity | Equation |
| --- | --- |
| TOF corrected distance | `D_TOF,c = a * (D_measured / 1000) + b`  (mm -> m; `a = tof_scale`, `b = tof_offset_m`) |
| Speed of sound | `v = 331.3 + 0.606 * T` m/s (T = configured reference temperature, default 20 C) |
| HC-SR04 raw distance | `D_U = t_echo * v / 2`  (`t_echo` in microseconds, round trip) |
| HC-SR04 corrected | `D_U,c = D_U + b_U` |
| Accelerometer attitude | `pitch = atan2(-a_x, sqrt(a_y^2 + a_z^2))`, `roll = atan2(a_y, a_z)` |
| Complementary filter | `theta_t = alpha * (theta_prev + omega * dt) + (1 - alpha) * theta_acc` (alpha default 0.98; pitch rate = gyro Y, roll rate = gyro X) |
| Mounting alignment | `pitch_eff = pitch + pitch_offset`, `roll_eff = roll + roll_offset` |
| Tilt-corrected vertical distance | `D_vertical = D * cos(pitch_eff) * cos(roll_eff)` |
| Sensor comparison | `E = D_U,c - D_TOF,c`; absolute difference; percentage relative to TOF with zero-denominator protection (`None` when `|D_TOF,c| < 1e-6 m`); warning above 30 mm |
| Ground elevation (only if sensor height is independently known) | `Z_ground = Z_sensor - D_vertical`; otherwise results are labelled *relative ground clearance / profile* (median-centred variation) |
| Manual station marks | Linear interpolation between operator-measured `(sequence, station)` marks; **no extrapolation** outside the marked range |
| Outlier detection | Rolling median + MAD (window 5, min 3 periods, 3.5 x MAD, 5 mm floor) |

MPU6050 bias estimation from stationary level samples subtracts `1 g` from mean `a_z`; all biases
are stored as correction values in versioned calibration records.

There is **no position integration** of the IMU and no claim of absolute position, absolute
elevation, cable sag or cable geometry.

---

## 4. The nine pages

1. **Home Dashboard** - mission-critical KPIs, sensor/MQTT/simulated-feed status tiles, survey
   progress, quality summary, recent events, architecture diagram; onboarding button to generate
   the SIMULATED sample surveys on an empty database.
2. **Live Sensor Monitoring** - auto-refreshing (fragment) latest readings, recent time-series
   charts, packet table with flags; start/stop a SIMULATED live feed and adjust pacing/faults.
3. **Distance Sensor Analysis** - TOF400F vs HC-SR04 corrected distances, signed/absolute
   disagreement, percentage disagreement, per-sensor statistics, flagged packets.
4. **IMU Monitoring** - pitch/roll (fused vs accelerometer-only), accelerometer and gyroscope
   traces, magnitude and vibration residual (RMS/peak), corrected gyro statistics.
5. **Ground-Clearance Analysis** - tilt-corrected vertical clearance, tilt-correction effect,
   relative clearance variation, optional relative ground profile when sensor height is given,
   station-mark coverage.
6. **Calibration** - active calibration summary; calculators (TOF two-point, HC-SR04 single-point,
   MPU6050 bias estimator from stationary samples); save versioned calibration records; activate;
   reprocess a survey from raw with any calibration.
7. **Data Analysis** - quality score and flag summary, flagged packet tables, display-only
   smoothing (median/mean, window, outlier masking), consolidated statistics, and repeatability
   comparison across multiple surveys (station or normalised progress axis, no extrapolation).
8. **Survey Management** - create surveys, status lifecycle (planned -> running <-> paused ->
   completed), manual station marks, SIMULATED tools (sample surveys, planned live-demo survey),
   MQTT listener controls and command publishing.
9. **Reports** - PDF report and raw/processed/event CSV downloads (SIMULATED-tagged filenames),
   report previews and contents description.

Every page carries the Phase 1 limitation statement.

---

## 5. Quick start (Windows / local development)

Requirements: Python 3.11+ (tested on 3.12).

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# Optional: create the DB and pre-generate the SIMULATED sample dataset + exports
python scripts/init_db.py
python scripts/generate_sample_data.py

# Run the app (LAN-accessible on port 8501)
streamlit run app.py
```

Open <http://localhost:8501>. On an empty database the Home page offers
**"Generate simulated sample surveys (SIMULATED)"** - or use the scripts above.

### Try it without hardware

1. Home Dashboard -> **Generate simulated sample surveys** (creates `ACSSLS-SIM-001/002`,
   158 packets each: 155 valid, 3 invalid, 3 missing sequences, 1 outlier, quality score 98.4).
2. Explore **Distance Sensor Analysis**, **IMU Monitoring**, **Ground-Clearance Analysis**,
   **Data Analysis** (repeatability across the two simulated runs) and **Reports** (download PDF/CSV).
3. **Survey Management -> Create planned SIMULATED live-demo survey**, then **Live Sensor
   Monitoring -> Start simulated feed** to watch packets stream in, then stop it.
4. **Calibration -> Reprocess survey** with the factory-default calibration to see processed
   values change while raw data stays untouched.

All simulated data is labelled SIMULATED in the UI, in the database (`is_simulated`), in report
banners and in exported file names. Simulated values are never presented as real measurements.

---

## 6. Configuration

Environment variables (all optional):

| Variable | Default | Meaning |
| --- | --- | --- |
| `ACSSLS_DATA_DIR` | `./data` | Data directory (DB + sample exports) |
| `ACSSLS_DB_PATH` | `<data>/acssls.db` | SQLite database path |
| `ACSSLS_MQTT_HOST` | `localhost` | MQTT broker host |
| `ACSSLS_MQTT_PORT` | `1883` | MQTT broker port |

Engineering defaults (thresholds, topics, sensor limits) are in `acssls/config.py`. Streamlit
server/theme settings are in `.streamlit/config.toml`.

### MQTT topics

| Topic | Direction | Purpose |
| --- | --- | --- |
| `acssls/v1/rover/telemetry` | ESP32 -> Pi | Sensor telemetry JSON (schema v1, QoS 1) |
| `acssls/v1/rover/status` | ESP32 -> Pi | Rover online/offline (LWT retained) |
| `acssls/v1/survey/commands` | Pi -> ESP32 | start / pause / resume / stop / calibrate_mpu / ping |

Start the in-app listener from **Survey Management -> MQTT listener**, or run it stand-alone:

```bash
python -m acssls.mqtt_bridge --host localhost --port 1883 --db data/acssls.db
```

Message formats and backend handling rules are in [`docs/mqtt_spec.md`](docs/mqtt_spec.md).
The reference ESP32 sketch is [`esp32/acssls_rover_esp32.ino`](esp32/acssls_rover_esp32.ino)
(PubSubClient, VL53L1X, direct-register MPU6050, HC-SR04 echo; adjust pin/level shifting and
calibration to your hardware).

### Raspberry Pi 4 deployment

See [`docs/deployment.md`](docs/deployment.md): OS packages, venv, Mosquitto listener config,
`systemd` units for the MQTT bridge and Streamlit, network/firewall notes, field checklist,
backup and troubleshooting.

---

## 7. Calibration workflow

1. **TOF400F** - two-point calibration: set two known reference distances, solve
   `reference = a * measured + b`.
2. **HC-SR04** - single-point offset: `b_U = reference - measured` at known temperature; the
   configured reference temperature is used for speed of sound and is disclosed.
3. **MPU6050** - keep the rover stationary and level; the bias estimator subtracts mean errors
   (including `a_z - 1 g`) from stationary samples.
4. Save as a **versioned calibration record** (optionally activate it), then **reprocess** any
   survey from its preserved raw readings.

Procedures, sign conventions and worked examples: [`docs/calibration.md`](docs/calibration.md).

---

## 8. Tests

```bash
python -m pytest -q
```

- `tests/test_calculations.py` - every equation, sign convention, edge case and zero-denominator
  protection.
- `tests/test_telemetry.py` - valid/invalid MQTT payload validation.
- `tests/test_database.py` - calibration versioning, survey lifecycle, raw/processed storage,
  station marks, reprocessing.
- `tests/test_ingest.py` - accept/duplicate/unknown-survey rejection, malformed payloads,
  sequence gaps, out-of-order, non-monotonic timestamps, flag behaviour, verbatim raw storage.
- `tests/test_simulator.py` - determinism, injected faults, calibration recovery, sample dataset.
- `tests/test_reports.py` - PDF generation and SIMULATED markers, CSV exports, slug handling.
- `tests/test_app_smoke.py` - all 9 pages render on empty and populated databases, onboarding
  button, sidebar survey switch, simulated live feed start/stop.

---

## 9. Safety, integrity and assumptions

- Raw telemetry is stored permanently and verbatim before any processing.
- Invalid, missing or out-of-range readings are flagged and stored as NULL; nothing is fabricated
  or replaced. Outliers are flagged, never removed or smoothed in stored data.
- SIMULATED data is always identified (UI banners, DB `is_simulated`, report footers and file
  names). Delete `data/acssls.db` to start a clean real-data database.
- Timestamps and calibration versions are preserved; reprocessing never modifies raw rows.
- The console only sends advisory commands on the commands topic; it does not control motors or
  replace rover safety controls.
- Assumptions: sensors face downward and are aligned with the body axes; level stationary
  reference for MPU bias; configured reference temperature for speed of sound; manual station
  positions are measured independently by the operator; no wheel encoder, GPS or absolute
  positioning.

## 10. Deliverables map

| Deliverable | Location |
| --- | --- |
| Architecture diagram | `docs/architecture_diagram.svg`, `docs/architecture.md` |
| Complete UI (9 pages) | `app.py`, `acssls/ui/*.py` |
| Executable source (modular) | `acssls/*.py`, `app.py`, `scripts/*.py` |
| DB schema + init script | `acssls/schema.sql`, `scripts/init_db.py` |
| MQTT JSON spec | `docs/mqtt_spec.md` |
| ESP32 example + sensor guidance | `esp32/acssls_rover_esp32.ino`, `docs/deployment.md` |
| Calibration procedures + equations | `docs/calibration.md`, Calibration page |
| Sample simulated dataset | `data/sample/*` (regenerate with `scripts/generate_sample_data.py`) |
| Interactive Plotly graphs | `acssls/charts.py`, all analysis pages |
| PDF + CSV export | `acssls/reporting.py`, Reports page |
| Requirements | `requirements.txt` |
| Raspberry Pi 4 deployment | `docs/deployment.md` |
| Tests | `tests/` |
