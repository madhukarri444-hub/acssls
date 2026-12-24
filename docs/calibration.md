# ACSSLS Phase 1 — Calibration Procedures and Documented Equations

This guide defines every equation used by the application, the sign conventions, and the step-by-step
procedures for producing a calibration record. The same text is summarised inside the **Calibration**
page and the PDF report.

## 1. Sign conventions (important)

| Parameter | Stored as | Applied as |
|---|---|---|
| `tof_scale` (a) | dimensionless | multiplies measured metres |
| `tof_offset_m` (b) | metres | **added** to scaled TOF distance |
| `ultrasonic_offset_m` | metres | **added** to echo-time distance |
| `accel_bias_x/y/z_g` | g | **subtracted** from raw accelerometer |
| `gyro_bias_x/y/z_dps` | °/s | **subtracted** from raw gyroscope |
| `mounting_pitch_offset_deg`, `mounting_roll_offset_deg` | degrees | **added** to body pitch/roll before tilt correction |
| `reference_temperature_c` | °C | used in sound-speed equation (assumption, no temperature sensor) |
| `complementary_alpha` | 0–1 | gyro weight in complementary filter (default 0.98) |
| `sensor_separation_m` | metres | documented spacing between TOF400F and HC-SR04 (metadata) |

Raw telemetry always stays raw in `raw_sensor_readings`. All corrections are applied only when creating
`processed_readings`, which records the `calibration_id` used.

## 2. Equations

### 2.1 TOF400F (VL53L1 optical, millimetres)

```
D_TOF,c [m] = (D_measured [mm] / 1000) × a_T + b_T
```

Example (factory default `a=1, b=0`): `850 mm → 0.85 m`.

Valid range check: 10–4000 mm. A reading whose status is not `valid`, is missing, or lies outside this
range is flagged (`tof_missing`, `tof_invalid_status`, `tof_out_of_range`), stored as `NULL` in processed
outputs, and excluded from statistics; it is never replaced.

### 2.2 HC-SR04 ultrasonic

```
v_s [m/s] = 331.3 + 0.606 × T          (T = reference air temperature, °C)
D_U,raw [m] = echo_time_us × 1e-6 × v_s / 2
D_U,c [m] = D_U,raw + ultrasonic_offset_m
```

Example at `T = 20 °C`: `v_s = 343.42 m/s`; `5000 µs → 0.85855 m`; with `b_U = −8 mm` →
`0.85055 m`.

If `echo_time_us` is absent, the backend falls back to `distance_cm / 100` (the rover-reported
distance), and still applies the offset. When both are present the echo time is preferred because it
uses the configured speed of sound consistently. Valid range: 2–400 cm.

Because no temperature sensor exists, `T` is a documented assumption stored in the calibration record
and in each survey; the sound speed actually used is displayed on the analysis pages and in the PDF.

### 2.3 MPU6050 bias correction and tilt

```
a_corr = a_raw − accel_bias      [g]
ω_corr = ω_raw − gyro_bias       [°/s]
```

Accelerometer-only tilt:

```
pitch_acc = atan2(−a_x, sqrt(a_y² + a_z²))     [deg]
roll_acc  = atan2(a_y, a_z)                    [deg]
```

Example: `a = (0.08, 0.05, 0.995) g` → `pitch ≈ −4.59°`, `roll ≈ +2.88°` (as an illustration of the
formula; any real reading depends on the mounted sensor).

### 2.4 Complementary filter

For each packet (pitch rate = gyro Y, roll rate = gyro X by documented convention):

```
pitch_t = α (pitch_{t-1} + gyro_y × Δt) + (1 − α) pitch_acc
roll_t  = α (roll_{t-1}  + gyro_x × Δt) + (1 − α) roll_acc
```

* `α` = `complementary_alpha` (default **0.98**, range 0–1; higher = trust gyro more, lower = trust
  accelerometer more).
* `Δt` = timestamp difference between consecutive packets, clamped to 0–10 s.
* The first packet of a survey (or after reprocessing) initialises `pitch`/`roll` from the accelerometer
  angles; if the accelerometer is invalid, the filter holds its previous state and the packet is flagged.
* Filter state is carried across packets in timestamp order. Out-of-order packets are flagged and
  processed with the current state.

Example: `pitch_{t-1} = 2.0°`, `gyro_y = 1.5 °/s`, `Δt = 0.1 s`, `pitch_acc = 2.5°`, `α = 0.98` →
prediction `2.15°`; fused `0.98 × 2.15 + 0.02 × 2.5 = 2.157°`.

### 2.5 Tilt-corrected vertical distance

```
pitch_eff = pitch + mounting_pitch_offset_deg
roll_eff  = roll  + mounting_roll_offset_deg
D_v = D_corrected × cos(pitch_eff) × cos(roll_eff)
```

Example: `D = 0.85 m`, `pitch = 5°`, `roll = 3°`, no mounting offsets →
`0.85 × cos 5° × cos 3° = 0.85 × 0.994829 = 0.845605 m` (about 4.4 mm smaller than the raw distance).

`D_v` is computed separately for the TOF400F and the HC-SR04, and only when the source distance is valid.

### 2.6 Sensor comparison

```
E       = D_U,c − D_TOF,c                (signed, metres)
|E|     = |E|
pct     = 100 × E / D_TOF,c              (undefined if |D_TOF,c| < 1e-6 m → reported as "-")
warning if |E| > 0.030 m (30 mm)
```

Example: `0.85855 m` (ultrasonic) vs `0.85000 m` (TOF) → `E = +8.55 mm`, `pct ≈ +1.006 %`.

### 2.7 Ground elevation / clearance

```
Zg = Zs − Dv        only when Zs (reference_sensor_height_m) is recorded
```

`Zs` is an operator-entered constant height of the sensor reference above a chosen datum. The output is
therefore labelled a **relative ground-height estimate**, not a surveyed absolute elevation. Without
`Zs`, only relative clearance is reported. Clearance variation is `(D_v − median(D_v)) × 1000` mm.

### 2.8 Manual station interpolation

Stations are tied to packet sequence numbers. Between two marks `(s₁, x₁)` and `(s₂, x₂)`:

```
station(s) = x₁ + (x₂ − x₁) × (s − s₁) / (s₂ − s₁)
```

for `s₁ ≤ s ≤ s₂` only. Packets outside the marked range keep `station = NULL` (no extrapolation).
Packet-provided `station_m` (if a future rover adds positioning) takes precedence over manual marks.

### 2.9 Outlier flagging (Hampel / MAD)

For each packet, over a centered window of 5 samples (minimum 3) on `tilt_tof_m` and `tilt_ultrasonic_m`:

```
MAD = median(|x − median(x)|)
scale = max(1.4826 × MAD, 0.005 m)
outlier if |x − median(x)| > 3.5 × scale
```

Outliers are **flagged only** (`is_outlier=1`, `outlier` in `quality_flags`); stored values are unchanged.
The display filter on *Data Analysis* optionally masks them before smoothing.

## 3. Calibration procedures

Tools needed: tape measure (or calibrated reference targets), flat hard target surface, level surface,
notebook. Use the **Calibration** page calculators to compute values, then save them as a new calibration
record. Do not edit or delete existing records; create a new one and activate/reprocess instead.

### 3.1 TOF400F — two-point calibration

1. Mount the rover so the TOF400F points downward at a flat, hard target (e.g. a board on the floor).
2. Measure the perpendicular distance from the TOF400F optical reference to the target with the tape:
   `ref₁` (e.g. 0.500 m). Record the raw TOF reading `D₁` in mm from the live packet / raw table.
3. Repeat at a second distance `ref₂` (e.g. 1.500 m) and record `D₂` in mm. Keep the two points at
   least 0.5 m apart and avoid the sensor's minimum range.
4. Solve `ref = a × (D_mm/1000) + b`:

   ```
   a = (ref₂ − ref₁) / (meas₂ − meas₁)
   b = ref₁ − a × meas₁
   ```

   Example: `ref₁ = 0.500 m @ 495 mm`, `ref₂ = 1.500 m @ 1505 mm` → `a = 1.0 / 1.010 = 0.990099`,
   `b = 0.500 − 0.990099 × 0.495 = +0.009901 m`.
5. Enter `a` and `b × 1000` mm in the calibration form (or click *Apply TOF values to form*).

Checks: target should be flat and matte; avoid measuring through grass or over edges; repeat each point
three times and use the median raw reading if readings jitter.

### 3.2 HC-SR04 — single-point offset

1. Point the HC-SR04 at a hard flat surface at normal incidence, at a tape-measured distance `ref`
   (typical 0.5–1.5 m; within 0.05–3 m).
2. Read the measured echo-time distance `meas` (m) from the raw table (or let the app compute it from
   `echo_time_us` at the configured reference temperature).
3. Offset `b_U = ref − meas`. Example: `ref = 0.800 m`, `meas = 0.806 m` → `b_U = −6.0 mm`.
4. Set the **reference air temperature** to the temperature expected at the survey site (or the current
   shade temperature). This value is an assumption and is disclosed in every report.

Checks: soft or angled targets cause echo loss or multi-path errors; validate against the TOF at several
distances; expect a 1–2 cm ultrasonic dead zone near the sensor.

### 3.3 MPU6050 — bias estimation

1. Place the rover stationary and level with the MPU6050 Z axis pointing up (verify with a spirit level).
2. Create a survey for bench calibration (e.g. `ACSSLS-BENCH-MPU`, clearly marked non-field) and record
   at least 100 stationary packets (or use any dedicated stationary survey with stationary samples).
3. In the **Calibration** page MPU6050 bias estimator, choose that survey and click *Estimate biases*:

   ```
   accel_bias_x = mean(a_x),  accel_bias_y = mean(a_y),  accel_bias_z = mean(a_z) − 1.0 g
   gyro_bias_x  = mean(ω_x),  gyro_bias_y  = mean(ω_y),  gyro_bias_z  = mean(ω_z)
   ```

   Example: mean accel `(0.015, −0.010, 1.020) g` → biases `(+0.015, −0.010, +0.020) g`; mean gyro
   `(0.30, −0.20, 0.10) °/s` → those three biases.
4. Click *Apply MPU biases to form* and save the calibration record.
5. For better gyro accuracy repeat the stationary capture with the sensor rotated on different axes and
   average the three gyro means.

Checks: any vibration, wind or slope biases the estimate; the Z-axis ±1 g assumption requires the sensor
board to be level, not the whole chassis.

### 3.4 Mounting offsets, alpha and other fields

* **Mounting pitch/roll offsets**: if the sensor board is tilted relative to the chassis that defines
  the rover frame (e.g. the MPU6050 is on a wedge), enter the offset angles that should be added to the
  body pitch/roll before computing `D_v`. Use 0 when the board is aligned with the chassis. Measure by
  placing the rover on a known slope (e.g. a board with a digital level) and comparing fused pitch/roll
  to the known inclination.
* **Complementary alpha**: start at 0.98 (gyro-dominant). Increase toward 0.99 if orientation is smooth
  but drifts; decrease toward 0.90–0.95 if the accelerometer is noisy/vibrating heavily, accepting slower
  response.
* **Sensor separation**: horizontal spacing between the TOF400F and HC-SR04 beams, recorded for
  documentation of how the two clearance readings relate along the path.
* **Mountings**: `Downward` for Phase 1; `Forward`/`Backward` are selectable for future configurations
  and are recorded in survey metadata.
* **Reference temperature**: the assumed air temperature used for the sound speed.

## 4. Versioning, activation and reprocessing

* A new calibration record gets a new `id`, `created_at` timestamp and `is_active` flag.
* Activating a record affects new surveys and live processing from then on.
* Each survey stores the `calibration_id` it uses. Changing calibration does **not** rewrite raw data.
* To apply a different calibration to existing readings: **Calibration → Reprocess a survey with a
  calibration**. This deletes only the derived `processed_readings` for that survey and replays the
  preserved raw packets in timestamp order, restarting the complementary filter, recomputing outlier
  flags and stations, and updating the survey's `calibration_id`. A `calibration_reprocessed` event is
  logged.
* Recommended flow: create survey with the current calibration → record → if calibration changes later,
  create the new record, reprocess the survey, compare results, then export the report (the PDF shows the
  calibration record used).

## 5. Simulated sample calibration

`data/sample` and the SIMULATED surveys `ACSSLS-SIM-001` / `ACSSLS-SIM-002` use a synthetic bench
calibration (`Simulated bench calibration (SIMULATED)`): `tof_scale=1.0`, `tof_offset=0`, ultrasonic
offset `−8 mm`, accel biases `(+15, −10, +20) mg`, gyro biases `(+0.30, −0.20, +0.10) °/s`, mounting
offsets 0°, `sensor_separation=0.06 m`, reference temperature 20 °C, alpha 0.98. The simulator adds the
inverse of these corrections so that calibrated processing recovers the synthetic truth. These numbers
are illustrative only and are **not** real sensor calibration values.

## 6. Limitations that calibration cannot remove

* No temperature sensor: sound speed and ultrasonic offset are only valid near the assumed temperature.
* No encoder, GPS or surveyed elevation reference: no absolute position, absolute elevation, cable sag or
  cable geometry can be derived, regardless of calibration quality.
* The IMU is never integrated for position; heading drift and mounting offsets affect orientation only.
* Two ground-facing sensors cannot measure the cable above; Phase 1 results describe ground clearance
  beneath the rover.
