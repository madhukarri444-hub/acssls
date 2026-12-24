# ACSSLS Phase 1 — Deployment Guide (Raspberry Pi 4)

Target: Raspberry Pi 4 (2 GB RAM or more, 32 GB+ microSD, Raspberry Pi OS Bookworm 64-bit) acting as
MQTT broker host, backend, SQLite store and Streamlit web server on the local network. Internet access is
required only for initial package installation; field operation is LAN-only.

```
ESP32 rover ──Wi-Fi──► Raspberry Pi 4 (Mosquitto :1883) ──► mqtt_bridge (systemd) ──► SQLite data/acssls.db
                                                                                          ▲
LAN browser ──► Streamlit console (:8501) ────────────────────────────────────────────────┘──► PDF / CSV
```

## 1. Raspberry Pi OS preparation

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y python3 python3-venv python3-pip git mosquitto mosquitto-clients sqlite3 ufw
sudo systemctl enable --now mosquitto
```

Optional but recommended: give the Pi a static IP on the router (or DHCP reservation) and enable mDNS
(`avahi-daemon`, installed by default) so the console is reachable at `http://acssls-pi.local:8501`.
Keep the Pi clock accurate (`timedatectl`; enable NTP) so event and report timestamps are correct.

## 2. Install the application

Copy the project directory to the Pi (from Windows: `scp -r ACSSLS pi@acssls-pi.local:/home/pi/acssls`,
or `git clone`), then:

```bash
cd /home/pi/acssls
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python scripts/init_db.py
python scripts/generate_sample_data.py     # optional SIMULATED samples for verification
```

This creates `data/acssls.db` and exports sample files into `data/sample/`. Verify the backend quickly:

```bash
pytest -q
```

Configuration is via environment variables (optional):

| Variable | Default | Purpose |
|---|---|---|
| `ACSSLS_DB_PATH` | `data/acssls.db` | SQLite file path |
| `ACSSLS_DATA_DIR` | `data` | Base data directory |
| `ACSSLS_MQTT_HOST` | `localhost` | Default broker host |
| `ACSSLS_MQTT_PORT` | `1883` | Default broker port |

## 3. Configure Mosquitto

Create `/etc/mosquitto/conf.d/acssls.conf`:

```
listener 1883 0.0.0.0
allow_anonymous true
persistence true
persistence_location /var/lib/mosquitto/
log_dest syslog
```

```bash
sudo systemctl restart mosquitto
sudo systemctl status mosquitto
# local publish/subscribe test (two terminals)
mosquitto_sub -h localhost -t 'acssls/#' -v
mosquitto_pub -h localhost -t acssls/v1/rover/status -m '{"schema_version":1,"device_id":"TEST","status":"online"}'
```

`allow_anonymous true` is acceptable only on a trusted isolated LAN. For any shared or untrusted network,
disable anonymous access and use credentials or TLS:

```bash
sudo mosquitto_passwd -c /etc/mosquitto/passwd acssls
# /etc/mosquitto/conf.d/acssls.conf: allow_anonymous false ; password_file /etc/mosquitto/passwd
```

Then pass the same username/password to the bridge (`--username/--password`, or the fields in *Survey
Management → Live data source: MQTT listener*) and configure them in the ESP32 sketch.

Firewall (if `ufw` is enabled): `sudo ufw allow 1883/tcp` and `sudo ufw allow 8501/tcp`, restricted to
your LAN subnet where possible.

## 4. Run the MQTT bridge as a service

`/etc/systemd/system/acssls-mqtt.service`:

```ini
[Unit]
Description=ACSSLS MQTT telemetry bridge
After=network-online.target mosquitto.service
Wants=network-online.target mosquitto.service

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/acssls
Environment=PYTHONUNBUFFERED=1
Environment=ACSSLS_DB_PATH=/home/pi/acssls/data/acssls.db
ExecStart=/home/pi/acssls/.venv/bin/python -m acssls.mqtt_bridge --host localhost --port 1883 --db /home/pi/acssls/data/acssls.db
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now acssls-mqtt
journalctl -u acssls-mqtt -f
```

The bridge subscribes to `acssls/v1/rover/telemetry` and `acssls/v1/rover/status`, validates packets,
writes raw and processed readings to SQLite and logs system events. It reconnects automatically if
Mosquitto restarts.

> Run **either** the systemd bridge **or** the in-app listener (Survey Management → *Start listener*),
> not both at once. Duplicates are rejected safely, but one ingest path is cleaner.

## 5. Run the Streamlit console as a service

`/etc/systemd/system/acssls-web.service`:

```ini
[Unit]
Description=ACSSLS Streamlit survey console
After=network-online.target acssls-mqtt.service
Wants=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/acssls
Environment=PYTHONUNBUFFERED=1
Environment=ACSSLS_DB_PATH=/home/pi/acssls/data/acssls.db
Environment=ACSSLS_MQTT_HOST=localhost
Environment=ACSSLS_MQTT_PORT=1883
ExecStart=/home/pi/acssls/.venv/bin/streamlit run app.py --server.headless true --server.address 0.0.0.0 --server.port 8501
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now acssls-web
journalctl -u acssls-web -f
```

Open `http://<pi-ip>:8501` (or `http://acssls-pi.local:8501`) from any browser on the same LAN.
Streamlit has no built-in authentication; keep the console on the trusted LAN, or place it behind a VPN
or an authenticating reverse proxy (e.g. Caddy/Nginx with basic auth/TLS) if it must be reachable more
widely.

## 6. Flash and wire the ESP32 rover

Reference firmware: `esp32/acssls_rover_esp32.ino`. In Arduino IDE install the **ESP32 board package**
(Espressif) and libraries **PubSubClient** (Nick O'Leary) and **VL53L1X** (Pololu). Select board
*ESP32 Dev Module*, edit at the top of the sketch:

```cpp
const char* WIFI_SSID   = "YOUR_WIFI_SSID";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* MQTT_HOST   = "192.168.1.50";       // Raspberry Pi IP running Mosquitto
const char* SURVEY_ID   = "ACSSLS-FIELD-001";   // must match a survey created in the app
const char* DEVICE_ID   = "ROVER_01";
```

Wiring (default pins): I²C SDA GPIO21, SCL GPIO22 shared by TOF400F (VL53L1X, address 0x29) and MPU6050
(0x68, AD0 to GND); HC-SR04 TRIG GPIO5, ECHO GPIO18 **through a 5 V→3.3 V divider** (ECHO is 5 V); status
LED GPIO2. Power the sensors from 3.3 V where supported (HC-SR04 VCC normally 5 V), common ground.

Upload, then verify the stream:

```bash
mosquitto_sub -h localhost -t 'acssls/#' -v
```

In the web console: create survey `ACSSLS-FIELD-001` (Survey Management) with your calibration,
location, reference temperature and optional reference sensor height → **Start survey** → walk the span
and enter manual station marks → **Complete survey** → review analysis pages → export reports.

## 7. Field operating checklist

1. Power the Pi and wait for services: `systemctl is-active mosquitto acssls-mqtt acssls-web`.
2. Check the rover status topic is `online` (logged as `rover_status` events or visible in bridge logs).
3. Create the survey, confirm calibration record and reference temperature, then Start it.
4. Confirm data on **Home Dashboard** / **Live Sensor Monitoring**; watch quality flags.
5. Mark stations with a tape as the rover crosses them (Survey Management → Manual station marks).
6. Complete the survey; data stays frozen for analysis. Add any missing station marks afterwards (they
   refresh the station assignments without touching raw data).
7. Review **Data Analysis** (quality score, flags, outliers) and **Reports** (PDF + CSV). Always label
   exports correctly; never present SIMULATED data as measurements.

## 8. Backup and maintenance

```bash
# consistent SQLite backup (safe while services are running)
mkdir -p ~/acssls_backups
sqlite3 /home/pi/acssls/data/acssls.db ".backup '/home/pi/acssls_backups/acssls_$(date +%Y%m%d_%H%M).db'"
# raw exports for archival
# Reports page -> download raw / processed / events CSV per survey
```

* SD-card wear: WAL mode is modest; for heavy daily logging consider an SSD or periodic DB archival.
* Logs: `journalctl -u acssls-mqtt -u acssls-web`; in-app audit trail in `system_events`.
* Updating code: stop services, pull/copy new code, `pip install -r requirements.txt`, run `pytest -q`,
  restart services. Database migrations are additive; keep a backup first.
* Time: enable NTP so `timestamp_ms`/`received_at` ordering and report timestamps are sensible.

## 9. Windows development quick start (no hardware)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\init_db.py
.\.venv\Scripts\python.exe scripts\generate_sample_data.py
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open http://localhost:8501, open **Survey Management** or **Home Dashboard** and use the SIMULATED
sample surveys or the simulated live feed. `pytest -q` runs the full test suite.

## 10. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Browser cannot open `:8501` | service down, wrong IP, firewall | `journalctl -u acssls-web -n 50`; `systemctl restart acssls-web`; open `8501/tcp`; check `server.address=0.0.0.0` |
| MQTT listener shows "Connecting" forever | Mosquitto not running / not listening on LAN / auth mismatch | `systemctl status mosquitto`; ensure `listener 1883 0.0.0.0`; if auth enabled, pass credentials; `mosquitto_sub -h <pi-ip> -t 'acssls/#'` from another machine |
| Packets logged as `telemetry_rejected` | malformed JSON, missing fields, wrong `schema_version`, bad status | compare with `docs/mqtt_spec.md`; check event message for the exact field error |
| Packets rejected "unknown survey" | `SURVEY_ID` in firmware not created in the app | create the survey first, or fix the firmware constant |
| Packets rejected "duplicate" | same sequence replayed / two ingest paths running | expected protection; use a new survey or new sequence numbers; run only one bridge |
| Data live in MQTT but not in the app | bridge writing different DB path | set the same `ACSSLS_DB_PATH` for both services; check `db.path` printed by the bridge |
| Station axis missing on charts | no station marks in survey | add marks in Survey Management; axis falls back to elapsed time |
| PDF error on Reports page | missing `reportlab` or unwritable data dir | `pip install -r requirements.txt`; check permissions on `data/` |
| Live view does not refresh | refresh selector set to *Manual* | choose 1–5 s refresh; confirm survey is running and feed/MQTT active |
| HC-SR04 reads `timeout` / erratic | angled or soft target, wiring, 5 V echo not divided | aim at hard surface, check TRIG/ECHO pins and level divider |
| TOF reads `invalid` or out of range | target closer than ~10 mm / beyond 4 m / bright sunlight or reflective surface | keep target within 10–4000 mm, matte surface |
| Quality score low | invalid packets, outliers or gaps | inspect flag table and events; verify sensor wiring and Wi-Fi stability |

## 11. Security and safety notes

* Operate on a trusted local network; never expose MQTT `1883` or Streamlit `8501` directly to the
  internet without authentication and TLS.
* The Streamlit app and MQTT commands are **advisory only** and never replace the rover's onboard safety
  controls (e.g. local stop button, motor interlocks, emergency stop).
* Simulated data must remain labelled SIMULATED; do not remove the marking when sharing exports.
