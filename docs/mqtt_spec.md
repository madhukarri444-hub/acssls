# ACSSLS Phase 1 — MQTT Telemetry Interface Specification

Version: `schema_version = 1` · Broker: Mosquitto (local LAN) · Transport: MQTT 3.1.1 over TCP 1883 (or TLS 8883).

All topics are rooted at `acssls/v1/`. Payloads are UTF-8 JSON objects (single line, no comments).

| Topic | Direction | QoS | Retain | Purpose |
|---|---|---|---|---|
| `acssls/v1/rover/telemetry` | ESP32 → Raspberry Pi | 1 | no | Sensor packets, one JSON object per message |
| `acssls/v1/rover/status` | ESP32 → Raspberry Pi | 1 | yes | Rover heartbeat / LWT `online` / `offline` |
| `acssls/v1/survey/commands` | operator / Pi → ESP32 | 1 | no | Advisory survey commands |

## 1. Telemetry packet

```json
{
  "schema_version": 1,
  "survey_id": "ACSSLS-FIELD-001",
  "device_id": "ROVER_01",
  "sequence": 105,
  "timestamp_ms": 1786800000000,
  "tof400f": { "distance_mm": 850.0, "status": "valid" },
  "ultrasonic": { "distance_cm": 85.8, "echo_time_us": 5000, "status": "valid" },
  "mpu6050": {
    "accel_x_g": 0.02, "accel_y_g": 0.01, "accel_z_g": 1.00,
    "gyro_x_dps": 0.5, "gyro_y_dps": 0.2, "gyro_z_dps": 0.1,
    "pitch_deg": 2.5, "roll_deg": 0.8
  },
  "station_m": null
}
```

### Field definitions

| Field | Type | Required | Rules |
|---|---|---|---|
| `schema_version` | integer | optional | Defaults to 1; any other value is rejected |
| `survey_id` | string | yes | Non-empty; must match an existing row in `surveys` |
| `device_id` | string | yes | Non-empty rover identifier; unique with survey + sequence |
| `sequence` | integer | yes | Non-negative, incremented by 1 per sample by the rover |
| `timestamp_ms` | integer | yes | Non-negative integer (ESP32 `millis()` or epoch ms); used for ordering and `time_s` |
| `tof400f.distance_mm` | number or null | optional | Raw TOF400F distance in millimetres |
| `tof400f.status` | string | yes | One of `valid`, `invalid`, `timeout`, `out_of_range`, `error`, `stale` |
| `ultrasonic.distance_cm` | number or null | optional | HC-SR04 distance in cm |
| `ultrasonic.echo_time_us` | number or null | optional | HC-SR04 echo time in µs; preferred by the backend when present |
| `ultrasonic.status` | string | yes | Same status vocabulary as TOF |
| `mpu6050.accel_x_g/y/z` | number | yes | Raw accelerometer in g (no bias correction on the rover) |
| `mpu6050.gyro_x_dps/y_dps/z_dps` | number | yes | Raw angular rate in °/s |
| `mpu6050.pitch_deg`, `roll_deg` | number or null | optional | Firmware orientation values, stored as `firmware_pitch_deg` / `firmware_roll_deg` for reference only; processing recomputes orientation |
| `station_m` | number or null | optional | Typically `null`; rover has no positioning sensor. Manual marks are entered in the app |

Rules:

* **Numbers must be finite JSON numbers** (not strings, not `NaN`/`Infinity`, not booleans). Use `null`
  for an unavailable distance when the status is not `valid`.
* Unknown extra keys are tolerated and preserved inside `raw_json`; they are ignored by processing.
* A malformed packet (invalid JSON, missing required field, wrong type, unknown status, wrong schema
  version) is **rejected**: nothing is written to the readings tables and a `telemetry_rejected`
  warning event is logged with the error list.
* Raw values must be sent uncalibrated. Calibration and bias correction are applied only on the Pi.

### Example: invalid / timeout packet

```json
{
  "schema_version": 1, "survey_id": "ACSSLS-FIELD-001", "device_id": "ROVER_01",
  "sequence": 106, "timestamp_ms": 1786800000100,
  "tof400f": { "distance_mm": null, "status": "invalid" },
  "ultrasonic": { "distance_cm": null, "echo_time_us": null, "status": "timeout" },
  "mpu6050": { "accel_x_g": 0.03, "accel_y_g": -0.01, "accel_z_g": 1.01, "gyro_x_dps": -0.1, "gyro_y_dps": 0.4, "gyro_z_dps": 0.05 },
  "station_m": null
}
```

This packet is accepted and stored (raw values preserved as `null`), all three sensors are marked
invalid/missing by flags, and the packet counts as invalid. No value is replaced with zero.

## 2. Rover status message

Published retained on `acssls/v1/rover/status` when the rover connects, and registered as the MQTT Last
Will and Testament (LWT) so the broker publishes `offline` if the link drops.

```json
{ "schema_version": 1, "device_id": "ROVER_01", "status": "online", "survey_id": "ACSSLS-FIELD-001", "fw": "acssls-p1-1.0" }
```

`status` values in `{"online","ready","idle","ok"}` are logged as info; anything else (including
`offline`) as a warning. Malformed status messages are logged as `mqtt_status_rejected`.

## 3. Survey commands

Published by the Raspberry Pi (Survey Management → *Publish a survey command*, or any MQTT client) and
subscribed by the ESP32. **Advisory only** — the rover's own safety controls and local stop logic remain
authoritative.

```json
{ "schema_version": 1, "command": "start", "survey_id": "ACSSLS-FIELD-001", "issued_at_ms": 1786800005123, "source": "acssls-pi" }
```

Valid commands: `start`, `pause`, `resume`, `stop`, `calibrate_mpu`, `ping`.
`ping` should be answered with a status message.

## 4. Backend handling semantics

1. **Parse/validate** (`acssls.telemetry.parse_telemetry`) → reject malformed with logged reasons.
2. **Survey lookup**: unknown `survey_id` → rejected (`Survey does not exist`), logged as `telemetry_rejected`.
3. **Survey lookup**: `survey_id` must exist in `surveys`; otherwise the packet is rejected and logged
   (`unknown_survey`). The ingest layer itself does not require the survey status to be `running` (so a
   paused survey can resume seamlessly and late packets are preserved); the operating workflow is to
   Start a survey before recording and Complete it when finished.
4. **Duplicate**: `(survey_id, device_id, sequence)` already in `raw_sensor_readings` → rejected as
   `duplicate`, logged, counters updated, no overwrite.
5. **Sequence gap**: if `sequence > last_sequence + 1`, packet is accepted, flagged `sequence_gap`
   (warning) and a `sequence_gap` warning event is logged. Missing packets are never reconstructed.
6. **Out-of-order**: `sequence <= last_sequence` (after duplicate check) → accepted, flagged
   `out_of_order_packet`, logged; the row is stored and processed with the current filter state.
7. **Timestamp**: `timestamp_ms < last_timestamp_ms` → flagged `non_monotonic_timestamp`; elapsed time
   on the time axis is clamped monotonic.
8. **Raw then processed**: the raw row (with verbatim `raw_json`) and the processed row are inserted in
   the same transaction; outliers are refreshed afterwards.
9. **Status topic**: stored as `rover_status` events and in bridge status counters.

Everything above is logged in `system_events` with severity, source (`mqtt`, `ingest`, `app`,
`simulator`) and details JSON, and is visible in Home Dashboard and in the events CSV/PDF report.

## 5. Simulated telemetry

`data/sample/telemetry_sample.jsonl` contains one line per SIMULATED packet for `ACSSLS-SIM-001`
(158 lines, exact `raw_json` stored by the backend). You can replay it to the backend without hardware:

```bash
mosquitto_pub -h localhost -t acssls/v1/rover/telemetry -q 1 -f data/sample/telemetry_sample.jsonl
```

`mosquitto_pub -f` sends the whole file as one message, so replay line-by-line instead, e.g.:

```bash
python - <<'PY'
import json, time, paho.mqtt.client as mqtt
c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2); c.connect("localhost", 1883); c.loop_start()
for line in open("data/sample/telemetry_sample.jsonl", encoding="utf-8"):
    c.publish("acssls/v1/rover/telemetry", line.strip(), qos=1); time.sleep(0.05)
c.loop_stop(); c.disconnect()
PY
```

Replaying into a database where the survey already has those sequences will produce `duplicate`
rejections (as designed). To ingest a replay, create a new survey whose `survey_id` matches the packet
`survey_id` (use an empty database or re-map the `survey_id` in the JSONL file); keep the SIMULATED
marking and never present replayed data as field data.

## 6. Broker configuration hints

Minimal Mosquitto configuration for a trusted local LAN (`/etc/mosquitto/conf.d/acssls.conf`):

```
listener 1883 0.0.0.0
allow_anonymous true
persistence true
persistence_location /var/lib/mosquitto/
log_dest syslog
```

For any untrusted or shared network, disable anonymous access and use credentials or TLS (see
`docs/deployment.md`).
