"""MQTT bridge for ACSSLS Phase 1 (Mosquitto + Paho MQTT).

Topics
  acssls/v1/rover/telemetry   ESP32 -> Raspberry Pi   JSON telemetry packets
  acssls/v1/rover/status      ESP32 -> Raspberry Pi   retained online/offline heartbeat
  acssls/v1/survey/commands   operator/Pi -> ESP32    start / pause / resume / stop commands

Run as a headless service on the Raspberry Pi:
    python -m acssls.mqtt_bridge --host localhost --port 1883
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from typing import Any, Callable

from . import config
from .database import Database, utc_now_iso
from .ingest import IngestResult, ingest_payload
from .telemetry import parse_telemetry

try:  # paho-mqtt >= 2.0
    from paho.mqtt import client as mqtt
    from paho.mqtt.enums import CallbackAPIVersion
except Exception:  # pragma: no cover - import guard for minimal environments
    mqtt = None  # type: ignore
    CallbackAPIVersion = None  # type: ignore

VALID_COMMANDS = {"start", "pause", "resume", "stop", "calibrate_mpu", "ping"}


class MqttBridge:
    """Paho MQTT subscriber that validates packets and writes them to SQLite."""

    def __init__(
        self,
        db: Database,
        host: str = config.MQTT_HOST,
        port: int = config.MQTT_PORT,
        *,
        username: str | None = None,
        password: str | None = None,
        client_id: str | None = None,
        on_status: Callable[[str], None] | None = None,
    ):
        if mqtt is None:
            raise RuntimeError("paho-mqtt is not installed. Install requirements.txt first.")
        self.db = db
        self.host = host
        self.port = int(port)
        self.username = username
        self.password = password
        self.client_id = client_id or f"acssls-pi-{int(time.time()) % 100000}"
        self.on_status = on_status
        self.connected = False
        self.last_error: str | None = None
        self.last_connected_at: str | None = None
        self.last_device_status: dict[str, Any] | None = None
        self.counters = {"accepted": 0, "duplicate": 0, "rejected": 0, "status_messages": 0}
        self._lock = threading.Lock()
        self._client: Any = None

    # ----------------------------------------------------------------- paho
    def _client_factory(self) -> Any:
        return mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
            protocol=mqtt.MQTTv311,
            clean_session=True,
        )

    def start(self) -> None:
        if self._client is not None:
            return
        client = self._client_factory()
        if self.username:
            client.username_pw_set(self.username, self.password or "")
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client = client
        try:
            client.connect_async(self.host, self.port, keepalive=config.MQTT_KEEPALIVE_S)
            client.loop_start()
            self.last_error = None
        except Exception as exc:  # pragma: no cover - network dependent
            self.last_error = str(exc)
            self._client = None
            raise

    def stop(self) -> None:
        client = self._client
        self._client = None
        self.connected = False
        if client is not None:
            try:
                client.disconnect()
                client.loop_stop()
            except Exception:
                pass

    def is_connected(self) -> bool:
        return bool(self.connected)

    def _set_status(self, text: str) -> None:
        if self.on_status:
            try:
                self.on_status(text)
            except Exception:
                pass

    # ------------------------------------------------------------- callbacks
    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        ok = getattr(reason_code, "is_failure", False) is False and str(reason_code) in {"Success", "0"}
        if not ok:
            self.connected = False
            self.last_error = f"Connection refused: {reason_code}"
            self._set_status(f"MQTT connect failed: {reason_code}")
            return
        self.connected = True
        self.last_error = None
        self.last_connected_at = utc_now_iso()
        client.subscribe(config.MQTT_TOPIC_TELEMETRY, qos=config.MQTT_QOS)
        client.subscribe(config.MQTT_TOPIC_STATUS, qos=config.MQTT_QOS)
        self.db.log_event(
            "mqtt_connected",
            f"MQTT bridge connected to {self.host}:{self.port}; subscribed to {config.MQTT_TOPIC_TELEMETRY} and {config.MQTT_TOPIC_STATUS}.",
            source="mqtt",
            details={"host": self.host, "port": self.port},
        )
        self._set_status("Connected")

    def _on_disconnect(self, client, userdata, flags=None, reason_code=None, properties=None) -> None:
        was_connected = self.connected
        self.connected = False
        if was_connected:
            self.db.log_event(
                "mqtt_disconnected",
                f"MQTT bridge disconnected from {self.host}:{self.port} (reason: {reason_code}). Automatic reconnect is active.",
                severity="warning",
                source="mqtt",
            )
        self._set_status(f"Disconnected ({reason_code}) - reconnecting")

    def _on_message(self, client, userdata, msg) -> None:
        topic = str(msg.topic)
        payload = msg.payload or b""
        if topic == config.MQTT_TOPIC_TELEMETRY:
            self.handle_telemetry(payload)
        elif topic == config.MQTT_TOPIC_STATUS:
            self.handle_status(payload)
        else:
            # Unknown topics are ignored; commands are published by this bridge, not consumed.
            pass

    # -------------------------------------------------------------- handlers
    def handle_telemetry(self, payload: bytes | str | dict[str, Any], *, is_simulated: bool = False) -> IngestResult:
        result = ingest_payload(self.db, payload, is_simulated=is_simulated, source="mqtt")
        with self._lock:
            if result.status == "accepted":
                self.counters["accepted"] += 1
            elif result.status == "duplicate":
                self.counters["duplicate"] += 1
            else:
                self.counters["rejected"] += 1
        return result

    def handle_status(self, payload: bytes | str | dict[str, Any]) -> dict[str, Any] | None:
        try:
            if isinstance(payload, (bytes, bytearray)):
                payload = payload.decode("utf-8")
            data = json.loads(payload) if isinstance(payload, str) else dict(payload)
        except Exception as exc:
            self.db.log_event("mqtt_status_rejected", f"Malformed rover status message: {exc}", severity="warning", source="mqtt")
            return None
        if not isinstance(data, dict):
            self.db.log_event("mqtt_status_rejected", "Rover status message must be a JSON object.", severity="warning", source="mqtt")
            return None
        self.last_device_status = data
        with self._lock:
            self.counters["status_messages"] += 1
        device_id = str(data.get("device_id") or "unknown")
        status = str(data.get("status") or "unknown")
        severity = "info" if status.lower() in {"online", "ready", "idle", "ok"} else "warning"
        self.db.log_event(
            "rover_status",
            f"Rover {device_id} status: {status}.",
            severity=severity,
            source="mqtt",
            survey_id=data.get("survey_id"),
            details=data,
        )
        return data

    def publish_command(self, command: str, survey_id: str | None = None, extra: dict[str, Any] | None = None) -> bool:
        """Publish an operator command to acssls/v1/survey/commands (best effort)."""
        if command not in VALID_COMMANDS:
            raise ValueError(f"Unknown command '{command}'. Valid: {sorted(VALID_COMMANDS)}")
        if self._client is None or not self.connected:
            return False
        payload = {
            "schema_version": 1,
            "command": command,
            "survey_id": survey_id,
            "issued_at_ms": int(time.time() * 1000),
            "source": "acssls-pi",
        }
        if extra:
            payload.update(extra)
        info = self._client.publish(config.MQTT_TOPIC_COMMANDS, json.dumps(payload), qos=config.MQTT_QOS)
        return info.rc == 0

    def status(self) -> dict[str, Any]:
        with self._lock:
            counters = dict(self.counters)
        return {
            "connected": self.connected,
            "host": self.host,
            "port": self.port,
            "last_error": self.last_error,
            "last_connected_at": self.last_connected_at,
            "counters": counters,
            "last_device_status": self.last_device_status,
            "running": self._client is not None,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ACSSLS MQTT telemetry bridge (Raspberry Pi service)")
    parser.add_argument("--host", default=config.MQTT_HOST, help="MQTT broker host (default: localhost)")
    parser.add_argument("--port", type=int, default=config.MQTT_PORT, help="MQTT broker port (default: 1883)")
    parser.add_argument("--db", default=None, help="SQLite database path (default: data/acssls.db)")
    parser.add_argument("--username", default=None)
    parser.add_argument("--password", default=None)
    args = parser.parse_args(argv)

    db = Database(args.db)
    bridge = MqttBridge(db, args.host, args.port, username=args.username, password=args.password, on_status=lambda s: print(f"[mqtt] {s}", flush=True))
    print(f"ACSSLS MQTT bridge starting. Broker {args.host}:{args.port}. Database: {db.path}", flush=True)
    bridge.start()
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("Stopping MQTT bridge...", flush=True)
    finally:
        bridge.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
