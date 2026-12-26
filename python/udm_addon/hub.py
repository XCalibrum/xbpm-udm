# SPDX-License-Identifier: Apache-2.0
"""Nasłuch w XBPM: jeden proces ``listen.py`` na urządzenie i źródło, wspólny dla wyzwalaczy i podglądu."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing, suppress
from pathlib import Path
from typing import Any

from udm_addon.executors import DeviceError

log = logging.getLogger("abpm.udm")

SCRIPT = Path(__file__).resolve().parent / "listen.py"
QUEUE = 500


class _Worker:
    def __init__(self, job: dict[str, Any], cwd: Path) -> None:
        self.job = job
        self.cwd = cwd
        self.loop = asyncio.get_running_loop()
        self.queues: set[asyncio.Queue[Any]] = set()
        self.ready = False
        self.ended: DeviceError | None = None
        self._stopped = False
        self._process: subprocess.Popen[bytes] | None = None
        self._guard = threading.Lock()
        threading.Thread(target=self._run, name="udm-listen", daemon=True).start()

    def _run(self) -> None:
        error = "Nasłuch urządzenia przerwał pracę."
        try:
            with self._guard:
                if self._stopped:
                    return
                self._process = process = subprocess.Popen(  # noqa: S603 - własny skrypt dodatku
                    [sys.executable, str(SCRIPT)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    cwd=self.cwd,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(json.dumps(self.job).encode("utf-8") + b"\n")
            process.stdin.flush()
            for line in process.stdout:
                data = json.loads(line)
                if "error" in data:
                    error = data["error"]
                    break
                self.loop.call_soon_threadsafe(self._put, None if data.get("ready") else data["message"])
        except (OSError, ValueError) as exc:
            error = str(exc)
        finally:
            self.stop()
            with suppress(RuntimeError):  # pętla XBPM już zamknięta
                self.loop.call_soon_threadsafe(self._put, DeviceError(error))

    def _put(self, item: Any) -> None:
        if item is None:
            self.ready = True
        elif isinstance(item, DeviceError):
            self.ended = item
        for queue in self.queues:
            if queue.full():
                queue.get_nowait()  # odbiorca nie nadąża: przepada najstarszy komunikat
                log.warning("UDM: zbyt wiele komunikatów z urządzenia, część pominięto")
            queue.put_nowait(item)

    def stop(self) -> None:
        with self._guard:
            self._stopped = True
            if self._process is not None:
                self._process.kill()


class Hub:
    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd
        self._workers: dict[str, _Worker] = {}

    async def listen(
        self, device: dict[str, Any], source: dict[str, Any]
    ) -> AsyncGenerator[dict[str, Any] | None, None]:
        """Oddaje ``None``, gdy urządzenie jest gotowe, potem komunikaty. Koniec nasłuchu to ``DeviceError``."""
        job = {
            "device": {k: device.get(k) for k in ("key", "kind", "name", "address", "info")},
            "source": source,
        }
        key = json.dumps(job, sort_keys=True)
        worker = self._workers.get(key)
        if worker is None or worker.ended:
            worker = self._workers[key] = _Worker(job, self.cwd)
        queue: asyncio.Queue[Any] = asyncio.Queue(QUEUE)
        worker.queues.add(queue)
        try:
            if worker.ready:
                yield None
            while True:
                item = await queue.get()
                if isinstance(item, DeviceError):
                    raise DeviceError(str(item))
                yield item
        finally:
            worker.queues.discard(queue)
            if not worker.queues:
                worker.stop()
                if self._workers.get(key) is worker:
                    del self._workers[key]


class Previews:
    """Podgląd na żywo na stronie urządzenia. Przeglądarka pyta o nowe komunikaty, a gdy przestanie, nasłuch gaśnie."""

    IDLE = 20.0
    LIMIT = 200

    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self._items: dict[str, dict[str, Any]] = {}

    def start(self, device: dict[str, Any], source: dict[str, Any]) -> str:
        ident = uuid.uuid4().hex
        item: dict[str, Any] = {
            "device": device["id"], "messages": [], "count": 0, "ready": False, "error": None,
            "seen": time.monotonic(),
        }
        item["task"] = asyncio.create_task(self._run(item, device, source))
        self._items[ident] = item
        return ident

    async def _run(self, item: dict[str, Any], device: dict[str, Any], source: dict[str, Any]) -> None:
        watchdog = asyncio.create_task(self._idle(item, asyncio.current_task()))
        try:
            async with aclosing(self.hub.listen(device, source)) as messages:
                async for message in messages:
                    if message is None:
                        item["ready"] = True
                        continue
                    item["count"] += 1
                    stamp = time.strftime("%H:%M:%S")
                    item["messages"].append({"n": item["count"], "time": stamp, "message": message})
                    del item["messages"][: -self.LIMIT]
        except DeviceError as exc:
            item["error"] = str(exc)
        finally:
            watchdog.cancel()

    async def _idle(self, item: dict[str, Any], task: asyncio.Task[None] | None) -> None:
        while time.monotonic() - item["seen"] < self.IDLE:
            await asyncio.sleep(2)
        if task:
            task.cancel()

    def read(self, ident: str, device_id: str, after: int) -> dict[str, Any] | None:
        now = time.monotonic()
        for old in [k for k, v in self._items.items() if now - v["seen"] > 10 * self.IDLE]:
            del self._items[old]
        item = self._items.get(ident)
        if item is None or item["device"] != device_id or item["task"].cancelled():
            return None
        item["seen"] = now
        fresh = [m for m in item["messages"] if m["n"] > after]
        return {"ready": item["ready"], "error": item["error"], "messages": fresh}

    def stop(self, ident: str, device_id: str) -> None:
        item = self._items.get(ident)
        if item and item["device"] == device_id:
            item["task"].cancel()
            del self._items[ident]

    def stop_device(self, device_id: str) -> None:
        for ident in [k for k, v in self._items.items() if v["device"] == device_id]:
            self.stop(ident, device_id)
