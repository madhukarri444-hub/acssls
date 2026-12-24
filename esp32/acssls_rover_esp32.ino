/*
 * ACSSLS Phase 1 - Reference ESP32 Rover Firmware
 * -------------------------------------------------
 * Automated Cable Sag and Span-Level Surveying System (Phase 1)
 *
 * Exactly three sensors are used:
 *   1. TOF400F (VL53L1X-based optical time-of-flight), downward-facing, raw distance in mm
 *   2. HC-SR04 ultrasonic, downward-facing, raw echo time in microseconds (+ cm estimate)
 *   3. MPU6050 IMU on the rover chassis, raw accelerometer (g) and gyroscope (deg/s)
 *
 * Data path:
 *   ESP32 -> Wi-Fi -> MQTT (Mosquitto on Raspberry Pi 4)
 *   Topic: acssls/v1/rover/telemetry   QoS 1, JSON, schema_version = 1
 *   Status/LWT topic: acssls/v1/rover/status (retained)
 *   Commands subscription: acssls/v1/survey/commands (advisory only)
 *
 * IMPORTANT
 *   - This firmware only acquires and publishes data. It does not drive motors or replace any
 *     rover safety controls (local stop button, interlocks, emergency stop must stay independent).
 *   - Raw values are sent uncalibrated. Calibration, tilt correction, complementary filtering
 *     and quality flags are applied on the Raspberry Pi.
 *   - timestamp_ms uses millis() (ESP32 uptime). The Pi computes elapsed time relative to the
 *     first packet. If you implement SNTP, replace currentTimestampMs() with epoch milliseconds.
 *   - The fixed JSON contract is documented in docs/mqtt_spec.md.
 *
 * Required Arduino libraries (Library Manager):
 *   - PubSubClient (Nick O'Leary)
 *   - VL53L1X (Pololu)
 *   - ESP32 board package (Espressif)
 *
 * Wiring (default pins, adjust below if needed):
 *   I2C SDA GPIO21, SCL GPIO22 -> TOF400F (VL53L1X, 0x29) and MPU6050 (0x68, AD0=GND), 3.3 V logic
 *   HC-SR04 TRIG GPIO5, ECHO GPIO18 through a 5V->3.3V resistor divider (e.g. 1k + 2k)
 *   Optional status LED GPIO2
 *
 * Sensor guidance:
 *   - Mount both distance sensors rigidly downward, perpendicular to the chassis, with a known
 *     vertical offset; record the sensor mounting and separation in the calibration record.
 *   - Keep the TOF400F optical window clean; its narrow field of view sees a small ground spot.
 *   - The HC-SR04 has a wide ~15 deg cone (and ~2 cm dead zone); keep it away from chassis parts,
 *     and use a hard target at normal incidence for calibration. Its ECHO pin is 5 V - divide it.
 *   - Mount the MPU6050 flat and firmly (foam tape or standoffs) near the rover center; align its
 *     Z axis upward when the chassis is level and record any mounting offsets in the app.
 */

#include <WiFi.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <VL53L1X.h>

// ------------------------------------------------------------------ user config
const char* WIFI_SSID     = "YOUR_WIFI_SSID";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* MQTT_HOST     = "192.168.1.50";   // Raspberry Pi 4 IP running Mosquitto
const uint16_t MQTT_PORT  = 1883;
const char* MQTT_USER     = nullptr;          // set if Mosquitto requires authentication
const char* MQTT_PASS     = nullptr;

const char* SURVEY_ID = "ACSSLS-FIELD-001";   // must exist in the app (create it before recording)
const char* DEVICE_ID = "ROVER_01";

const char* TOPIC_TELEMETRY = "acssls/v1/rover/telemetry";
const char* TOPIC_STATUS    = "acssls/v1/rover/status";
const char* TOPIC_COMMANDS  = "acssls/v1/survey/commands";

// ------------------------------------------------------------------ pins / timing
const uint8_t PIN_I2C_SDA      = 21;
const uint8_t PIN_I2C_SCL      = 22;
const uint8_t PIN_HCSR04_TRIG  = 5;
const uint8_t PIN_HCSR04_ECHO  = 18;
const uint8_t PIN_STATUS_LED   = 2;

const uint32_t SAMPLE_INTERVAL_MS   = 100;    // 10 Hz sampling
const uint32_t ULTRASONIC_TIMEOUT_US = 30000; // ~5 m round trip
const uint32_t WIFI_RETRY_MS        = 5000;
const uint32_t MQTT_RETRY_MS        = 3000;

// ------------------------------------------------------------------ sensor limits / constants
const float TOF_MIN_MM = 10.0f;
const float TOF_MAX_MM = 4000.0f;

// MPU6050 configuration: +/-16 g (2048 LSB/g), +/-2000 deg/s (16.4 LSB/(deg/s))
const uint8_t MPU_ADDR = 0x68;
const float ACCEL_LSB_PER_G    = 2048.0f;
const float GYRO_LSB_PER_DPS   = 16.4f;

WiFiClient netClient;
PubSubClient mqtt(netClient);
VL53L1X tof;

bool tofReady = false;
bool mpuReady = false;

uint32_t sequenceNo = 0;
uint32_t lastSampleMs = 0;
uint32_t lastWifiAttemptMs = 0;
uint32_t lastMqttAttemptMs = 0;
uint32_t lastMpuInitMs = 0;

// ================================================================== helpers
uint32_t currentTimestampMs() {
  return millis(); // replace with SNTP epoch ms if absolute time is required
}

void mpuWrite(uint8_t reg, uint8_t value) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(reg);
  Wire.write(value);
  Wire.endTransmission(true);
}

bool mpuRead(uint8_t reg, uint8_t count, uint8_t* out) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)MPU_ADDR, (int)count, (int)true) != count) return false;
  for (uint8_t i = 0; i < count; i++) out[i] = Wire.read();
  return true;
}

bool initMpu() {
  uint8_t who = 0;
  if (!mpuRead(0x75, 1, &who)) return false;            // WHO_AM_I
  if (!(who == 0x68 || who == 0x70 || who == 0x71 || who == 0x72 || who == 0x98)) return false;
  mpuWrite(0x6B, 0x01);                                  // PWR_MGMT_1: wake, PLL with X gyro
  delay(10);
  mpuWrite(0x1A, 0x03);                                  // CONFIG: DLPF ~44 Hz
  mpuWrite(0x1B, 0x18);                                  // GYRO_CONFIG: +/-2000 deg/s
  mpuWrite(0x1C, 0x18);                                  // ACCEL_CONFIG: +/-16 g
  return true;
}

// Reads bias-uncorrected accelerometer (g) and gyroscope (deg/s).
bool readMpu(float& ax, float& ay, float& az, float& gx, float& gy, float& gz) {
  uint8_t b[14];
  if (!mpuRead(0x3B, 14, b)) return false;
  int16_t rawAx = (int16_t)((b[0] << 8) | b[1]);
  int16_t rawAy = (int16_t)((b[2] << 8) | b[3]);
  int16_t rawAz = (int16_t)((b[4] << 8) | b[5]);
  int16_t rawGx = (int16_t)((b[8] << 8) | b[9]);
  int16_t rawGy = (int16_t)((b[10] << 8) | b[11]);
  int16_t rawGz = (int16_t)((b[12] << 8) | b[13]);
  ax = rawAx / ACCEL_LSB_PER_G;
  ay = rawAy / ACCEL_LSB_PER_G;
  az = rawAz / ACCEL_LSB_PER_G;
  gx = rawGx / GYRO_LSB_PER_DPS;
  gy = rawGy / GYRO_LSB_PER_DPS;
  gz = rawGz / GYRO_LSB_PER_DPS;
  return true;
}

bool initTof() {
  tof.setTimeout(500);
  if (!tof.init()) return false;
  tof.setDistanceMode(VL53L1X::Long);
  tof.setMeasurementTimingBudget(50000);                 // 50 ms budget, 10 Hz+ ranging
  tof.startContinuous(50);
  return true;
}

// Returns true when a usable raw distance is present. status uses the ACSSLS vocabulary.
bool readTof(float& distanceMm, const char*& status) {
  distanceMm = 0.0f;
  if (!tofReady) {
    status = "error";
    return false;
  }
  if (!tof.read(false)) {                                // no new sample ready
    return false;
  }
  uint8_t rs = tof.ranging_data.range_status;
  float mm = (float)tof.ranging_data.range_mm;
  if (rs == VL53L1X::RangeValid && mm >= TOF_MIN_MM && mm <= TOF_MAX_MM) {
    distanceMm = mm;
    status = "valid";
    return true;
  }
  status = (rs == VL53L1X::MinRangeFail || rs == VL53L1X::RangeValidMinRangeClipped || rs == VL53L1X::RangeValidMaxRangeClipped)
               ? "out_of_range"
               : "invalid";
  return false;
}

// HC-SR04: returns echo time in microseconds. Status is "valid", "timeout" or "out_of_range".
bool readUltrasonic(uint32_t& echoUs, float& distanceCm, const char*& status) {
  echoUs = 0;
  distanceCm = 0.0f;
  digitalWrite(PIN_HCSR04_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_HCSR04_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_HCSR04_TRIG, LOW);
  unsigned long duration = pulseIn(PIN_HCSR04_ECHO, HIGH, ULTRASONIC_TIMEOUT_US + 2000UL);
  if (duration == 0) {
    status = "timeout";
    return false;
  }
  if (duration > ULTRASONIC_TIMEOUT_US) {
    status = "out_of_range";
    return false;
  }
  echoUs = (uint32_t)duration;
  // Approximate cm at ~20 C. The Pi recomputes distance from echoUs using the configured temperature.
  distanceCm = (float)duration * 0.0343f / 2.0f;
  status = "valid";
  return true;
}

// ================================================================== MQTT
void publishStatus(const char* status, const char* extra) {
  if (!mqtt.connected()) return;
  char buf[256];
  if (extra && extra[0]) {
    snprintf(buf, sizeof(buf),
             "{\"schema_version\":1,\"device_id\":\"%s\",\"status\":\"%s\",\"survey_id\":\"%s\",\"fw\":\"acssls-p1-1.0\",%s}",
             DEVICE_ID, status, SURVEY_ID, extra);
  } else {
    snprintf(buf, sizeof(buf),
             "{\"schema_version\":1,\"device_id\":\"%s\",\"status\":\"%s\",\"survey_id\":\"%s\",\"fw\":\"acssls-p1-1.0\"}",
             DEVICE_ID, status, SURVEY_ID);
  }
  mqtt.publish(TOPIC_STATUS, buf, true);                 // retained
}

void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  if (strcmp(topic, TOPIC_COMMANDS) != 0) return;
  char msg[256];
  unsigned int n = length < sizeof(msg) - 1 ? length : sizeof(msg) - 1;
  memcpy(msg, payload, n);
  msg[n] = '\0';
  Serial.print("[cmd] ");
  Serial.println(msg);

  // Advisory commands only. Start/pause/resume/stop handling must be implemented in the rover's
  // own control logic WITH its independent safety interlocks; never bypass local safety controls.
  if (strstr(msg, "\"command\":\"ping\"") != nullptr) {
    publishStatus("online", "\"ack\":\"pong\"");
  }
  // Example hook (keep safety logic local, e.g. requestStart = true inside your motor controller):
  // if (strstr(msg, "\"command\":\"stop\"") != nullptr) { /* trigger LOCAL safe stop */ }
}

bool connectMqtt() {
  uint64_t mac = ESP.getEfuseMac();
  char clientId[32];
  snprintf(clientId, sizeof(clientId), "acssls-rover-%04X", (uint16_t)(mac & 0xFFFF));
  char willMsg[160];
  snprintf(willMsg, sizeof(willMsg),
           "{\"schema_version\":1,\"device_id\":\"%s\",\"status\":\"offline\"}", DEVICE_ID);
  bool ok = mqtt.connect(clientId, MQTT_USER, MQTT_PASS, TOPIC_STATUS, 1, true, willMsg);
  if (ok) {
    mqtt.subscribe(TOPIC_COMMANDS, 1);
    publishStatus("online", nullptr);
    Serial.println("[mqtt] connected");
  } else {
    Serial.print("[mqtt] connect failed, rc=");
    Serial.println(mqtt.state());
  }
  return ok;
}

// ================================================================== sampling
void sampleAndPublish() {
  float ax, ay, az, gx, gy, gz;
  if (!mpuReady || !readMpu(ax, ay, az, gx, gy, gz)) {
    Serial.println("[sample] MPU6050 unavailable - packet skipped (no fabricated values)");
    return;
  }

  float tofMm = 0.0f;
  const char* tofStatus = "invalid";
  bool tofOk = readTof(tofMm, tofStatus);

  uint32_t echoUs = 0;
  float usCm = 0.0f;
  const char* usStatus = "error";
  bool usOk = readUltrasonic(echoUs, usCm, usStatus);

  // Publish only when connected; sequence advances only for published packets so a reconnect does
  // not create artificial sequence gaps. (If you prefer to count every sample, move ++sequenceNo up.)
  if (!mqtt.connected()) {
    digitalWrite(PIN_STATUS_LED, !digitalRead(PIN_STATUS_LED));
    return;
  }

  unsigned long seq = (unsigned long)sequenceNo++;
  unsigned long long ts = (unsigned long long)currentTimestampMs();

  char tofVal[24];
  char usCmVal[24];
  char usEchoVal[24];
  if (tofOk) snprintf(tofVal, sizeof(tofVal), "%.1f", tofMm);
  else strcpy(tofVal, "null");
  if (usOk) {
    snprintf(usCmVal, sizeof(usCmVal), "%.1f", usCm);
    snprintf(usEchoVal, sizeof(usEchoVal), "%lu", (unsigned long)echoUs);
  } else {
    strcpy(usCmVal, "null");
    strcpy(usEchoVal, "null");
  }

  char buf[640];
  snprintf(buf, sizeof(buf),
           "{\"schema_version\":1,\"survey_id\":\"%s\",\"device_id\":\"%s\",\"sequence\":%lu,\"timestamp_ms\":%llu,"
           "\"tof400f\":{\"distance_mm\":%s,\"status\":\"%s\"},"
           "\"ultrasonic\":{\"distance_cm\":%s,\"echo_time_us\":%s,\"status\":\"%s\"},"
           "\"mpu6050\":{\"accel_x_g\":%.4f,\"accel_y_g\":%.4f,\"accel_z_g\":%.4f,"
           "\"gyro_x_dps\":%.3f,\"gyro_y_dps\":%.3f,\"gyro_z_dps\":%.3f},"
           "\"station_m\":null}",
           SURVEY_ID, DEVICE_ID, seq, ts,
           tofVal, tofStatus,
           usCmVal, usEchoVal, usStatus,
           ax, ay, az, gx, gy, gz);

  bool published = mqtt.publish(TOPIC_TELEMETRY, buf, false);
  digitalWrite(PIN_STATUS_LED, published ? HIGH : LOW);
  if (published && (sequenceNo % 50 == 0)) {
    Serial.printf("[sample] seq=%lu tof=%s(%s) us=%s(%s)\n", seq, tofVal, tofStatus, usEchoVal, usStatus);
  }
}

// ================================================================== Arduino entry points
void setup() {
  Serial.begin(115200);
  delay(200);
  pinMode(PIN_HCSR04_TRIG, OUTPUT);
  pinMode(PIN_HCSR04_ECHO, INPUT);
  pinMode(PIN_STATUS_LED, OUTPUT);
  digitalWrite(PIN_HCSR04_TRIG, LOW);
  digitalWrite(PIN_STATUS_LED, LOW);

  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(100000);

  mpuReady = initMpu();
  Serial.println(mpuReady ? "[init] MPU6050 ready" : "[init] MPU6050 NOT found - check wiring/address");
  tofReady = initTof();
  Serial.println(tofReady ? "[init] TOF400F ready" : "[init] TOF400F NOT found - check wiring/address");

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  lastWifiAttemptMs = millis();
  Serial.println("[wifi] connecting...");

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqttMessage);
  mqtt.setKeepAlive(30);
  mqtt.setBufferSize(768);

  lastSampleMs = millis();
  lastMpuInitMs = millis();
}

void loop() {
  uint32_t now = millis();

  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastWifiAttemptMs >= WIFI_RETRY_MS) {
      lastWifiAttemptMs = now;
      Serial.println("[wifi] reconnecting...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
  } else if (!mqtt.connected()) {
    if (now - lastMqttAttemptMs >= MQTT_RETRY_MS) {
      lastMqttAttemptMs = now;
      connectMqtt();
    }
  } else {
    mqtt.loop();
  }

  if (!mpuReady && now - lastMpuInitMs >= 5000) {
    lastMpuInitMs = now;
    mpuReady = initMpu();
    if (mpuReady) Serial.println("[init] MPU6050 recovered");
  }
  if (!tofReady && now - lastMpuInitMs >= 5000) {
    tofReady = initTof();
  }

  if (now - lastSampleMs >= SAMPLE_INTERVAL_MS) {
    lastSampleMs = now;
    sampleAndPublish();
  }
}
