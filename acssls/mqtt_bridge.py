"""CLI shim so the MQTT bridge can be launched as ``python -m acssls.mqtt_bridge``.

The implementation lives in :mod:`acssls.mqtt_client`; this module only exposes
the command-line entry point documented in the deployment guide.
"""
from __future__ import annotations

from .mqtt_client import VALID_COMMANDS, MqttBridge, main

__all__ = ["MqttBridge", "VALID_COMMANDS", "main"]

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
