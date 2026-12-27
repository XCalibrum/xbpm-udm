# SPDX-License-Identifier: Apache-2.0
"""Dane dodatku w katalogu ``addons-data/udm``: urządzenia i ustawienia w JSON, opisy dla serwerów MCP w ``specs``."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any


def device_id(key: str) -> str:
    """Stały identyfikator z klucza urządzenia (np. ``serial:12AB``)."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def write_json(path: Path, data: Any) -> None:
    """Zapis całości naraz: czytający nigdy nie widzi połowy pliku."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._devices = root / "devices.json"
        self._settings = root / "settings.json"
        self._lock = threading.Lock()

    def devices(self) -> dict[str, dict[str, Any]]:
        return dict(read_json(self._devices, {}))

    def get(self, ident: str) -> dict[str, Any] | None:
        return self.devices().get(ident)

    def put(self, device: dict[str, Any]) -> None:
        with self._lock:
            devices = self.devices()
            devices[device["id"]] = device
            write_json(self._devices, devices)
        if device.get("arm") is not None or device.get("arm_id"):
            self.write_spec(device)  # sąsiednie urządzenie czyta kalibrację i zgody z opisu

    def delete(self, ident: str) -> None:
        with self._lock:
            devices = self.devices()
            devices.pop(ident, None)
            write_json(self._devices, devices)
        for path in (self.root / "specs").glob(f"{ident}.*"):
            path.unlink(missing_ok=True)

    def spec_path(self, ident: str) -> Path:
        return self.root / "specs" / f"{ident}.json"

    def write_spec(self, device: dict[str, Any]) -> Path:
        path = self.spec_path(device["id"])
        fields = ("id", "name", "kind", "address", "info", "allow_writes", "operations", "arm", "arm_id")
        write_json(path, {f: device.get(f) for f in fields})
        return path

    def runtime(self, device: dict[str, Any]) -> dict[str, Any]:
        """Urządzenie do wykonania operacji w procesie XBPM: z katalogiem opisów sąsiadów."""
        return {**device, "_dir": str(self.root / "specs")}

    def settings(self) -> dict[str, str]:
        return {"runtime": "", "model": "", **read_json(self._settings, {})}

    def save_settings(self, runtime: str, model: str) -> None:
        write_json(self._settings, {"runtime": runtime, "model": model})
