"""Process-wide runtime for live services: simulated feed thread and MQTT bridge."""
from __future__ import annotations

import threading
import time
import zlib
from typing import Any

from . import config
from .database import Database, utc_now_iso
from .ingest import ingest_packet
from .mqtt_client import MqttBridge
from .simulator import generate_simulated_packets


class SimulationFeed(threading.Thread):
    """Feeds pre-generated SIMULATED packets into an empty, running survey."""

    def __init__(
        self,
        db: Database,
        survey_id: str,
        *,
        interval_s: float = 0.3,
        seed: int | None = None,
        include_faults: bool = False,
    ):
        super().__init__(daemon=True, name=f"acssls-sim-{survey_id}")
        self.db = db
        self.survey_id = survey_id
        self.interval_s = max(float(interval_s), 0.02)
        self.seed = int(seed) if seed is not None else int(zlib.crc32(survey_id.encode("utf-8")) % (2**31))
        self.include_faults = bool(include_faults)
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self._status: dict[str, Any] = {
            "running": True,
            "survey_id": survey_id,
            "sent": 0,
            "total": 0,
            "error": None,
            "started_at": utc_now_iso(),
            "finished_at": None,
            "simulated": True,
            "interval_s": self.interval_s,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._status.update(kwargs)

    def stop(self) -> None:
        self.stop_event.set()

    def run(self) -> None:  # noqa: D401 - thread entry point
        try:
            survey = self.db.get_survey(self.survey_id)
            if survey is None:
                raise RuntimeError(f"Survey '{self.survey_id}' does not exist.")
            if self.db.count_raw(self.survey_id) > 0:
                raise RuntimeError("Survey already contains readings; a simulated live feed needs an empty survey.")
            calib = self.db.get_calibration(survey["calibration_id"]) or self.db.get_active_calibration()
            packets = generate_simulated_packets(
                self.survey_id,
                calibration=calib,
                span_m=float(survey["span_length_m"] or config.NOMINAL_SPAN_M),
                interval_s=float(survey["target_sampling_interval_s"] or config.DEFAULT_SAMPLING_INTERVAL_S),
                seed=self.seed,
                include_faults=self.include_faults,
                timestamp_start_ms=int(time.time() * 1000),
            )
            self._update(total=len(packets))
            self.db.log_event(
                "simulation_started",
                f"SIMULATED live feed started for survey '{self.survey_id}': {len(packets)} synthetic packets, one every {self.interval_s:.2f} s.",
                source="simulator",
                survey_id=self.survey_id,
            )
            for packet in packets:
                if self.stop_event.is_set():
                    break
                result = ingest_packet(self.db, packet, is_simulated=True, source="simulator")
                with self._lock:
                    self._status["sent"] += 1
                    self._status["last_result"] = result.status
                self.stop_event.wait(self.interval_s)
            stopped_early = self.stop_event.is_set()
            status = self.snapshot()
            if not stopped_early:
                current = self.db.get_survey(self.survey_id)
                if current is not None and current["status"] in ("running", "paused"):
                    self.db.set_survey_status(self.survey_id, "completed", source="simulator")
            self.db.log_event(
                "simulation_stopped" if stopped_early else "simulation_finished",
                f"SIMULATED live feed {'stopped' if stopped_early else 'finished'} for survey '{self.survey_id}' after {status['sent']} of {status['total']} packets.",
                source="simulator",
                survey_id=self.survey_id,
            )
        except Exception as exc:  # pragma: no cover - defensive thread guard
            self._update(error=str(exc))
            try:
                self.db.log_event(
                    "simulation_error",
                    f"SIMULATED live feed error for survey '{self.survey_id}': {exc}",
                    severity="error",
                    source="simulator",
                    survey_id=self.survey_id,
                )
            except Exception:
                pass
        finally:
            self._update(running=False, finished_at=utc_now_iso())


class AcsslsRuntime:
    """Singleton holder for background services shared by all Streamlit pages."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sim: SimulationFeed | None = None
        self._last_sim_status: dict[str, Any] | None = None
        self._mqtt: MqttBridge | None = None

    # ------------------------------------------------------------ simulation
    def start_simulation(
        self,
        db: Database,
        survey_id: str,
        *,
        interval_s: float = 0.3,
        include_faults: bool = False,
        seed: int | None = None,
    ) -> tuple[bool, str]:
        with self._lock:
            if self._sim is not None and self._sim.is_alive():
                return False, f"A simulated live feed is already running for '{self._sim.survey_id}'."
            survey = db.get_survey(survey_id)
            if survey is None:
                return False, "Select or create a survey first."
            if survey["status"] != "running":
                return False, "Start the survey first (Survey Management -> Start), then start the simulated live feed."
            if db.count_raw(survey_id) > 0:
                return False, "This survey already contains readings. Create a new empty survey for a live simulated run, or use 'Generate simulated survey' for a completed sample."
            feed = SimulationFeed(db, survey_id, interval_s=interval_s, seed=seed, include_faults=include_faults)
            self._sim = feed
            self._last_sim_status = feed.snapshot()
        feed.start()
        return True, f"Simulated live feed started for '{survey_id}' (clearly marked SIMULATED)."

    def stop_simulation(self) -> tuple[bool, str]:
        with self._lock:
            feed = self._sim
        if feed is None or not feed.is_alive():
            return False, "No simulated live feed is running."
        feed.stop()
        return True, "Stop requested for the simulated live feed."

    def simulation_status(self) -> dict[str, Any]:
        with self._lock:
            feed = self._sim
        if feed is None:
            return {
                "running": False,
                "survey_id": None,
                "sent": 0,
                "total": 0,
                "error": None,
                "simulated": True,
                "interval_s": None,
            }
        snap = feed.snapshot()
        if feed.is_alive():
            snap["running"] = True
        return snap

    # ------------------------------------------------------------------ MQTT
    def start_mqtt(
        self,
        db: Database,
        host: str = config.MQTT_HOST,
        port: int = config.MQTT_PORT,
        *,
        username: str | None = None,
        password: str | None = None,
    ) -> tuple[bool, str]:
        with self._lock:
            if self._mqtt is not None and self._mqtt._client is not None:
                return False, f"MQTT listener is already active ({self._mqtt.host}:{self._mqtt.port})."
            try:
                bridge = MqttBridge(db, host, port, username=username, password=password)
                bridge.start()
                self._mqtt = bridge
            except Exception as exc:
                self._mqtt = None
                return False, f"Could not start MQTT listener: {exc}"
        return True, f"MQTT listener connecting to {host}:{port} (reconnects automatically)."

    def stop_mqtt(self) -> tuple[bool, str]:
        with self._lock:
            bridge = self._mqtt
            self._mqtt = None
        if bridge is None:
            return False, "MQTT listener is not running."
        bridge.stop()
        return True, "MQTT listener stopped."

    def mqtt_status(self) -> dict[str, Any]:
        with self._lock:
            bridge = self._mqtt
        if bridge is None:
            return {
                "running": False,
                "connected": False,
                "host": None,
                "port": None,
                "last_error": None,
                "counters": {"accepted": 0, "duplicate": 0, "rejected": 0, "status_messages": 0},
                "last_device_status": None,
            }
        return bridge.status()

    def publish_command(self, command: str, survey_id: str | None = None, extra: dict[str, Any] | None = None) -> bool:
        with self._lock:
            bridge = self._mqtt
        if bridge is None or not bridge.is_connected():
            return False
        try:
            return bridge.publish_command(command, survey_id, extra)
        except Exception:
            return False


_RUNTIME = AcsslsRuntime()


def get_runtime() -> AcsslsRuntime:
    return _RUNTIME
