# SPDX-License-Identifier: Apache-2.0
"""Osobny proces, który nasłuchuje jednego urządzenia: ``python listen.py``, zadanie w pierwszym wierszu wejścia.

Na wyjście idą wiersze JSON: ``{"ready": true}``, ``{"message": {...}}`` albo ``{"error": "..."}`` przed końcem.
Zawieszony sterownik albo program kamery nie dotyka XBPM, a zamknięcie wejścia kończy proces.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    _ADDON = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(_ADDON / "python")]
    sys.path.append(str(_ADDON / "site"))

from udm_addon import discovery, events, executors, helpers, inputs
from udm_addon.executors import DeviceError

Emit = Callable[[dict[str, Any]], None]
Ready = Callable[[], None]

MAX_LINE = events.MAX_TEXT
#: tyle nieudanych odczytów z rzędu kończy nasłuch błędem
FAILS = 3


class Lines:
    """Dzieli strumień bajtów na wiersze. Tekst bez końca wiersza oddaje ``flush`` po chwili ciszy."""

    def __init__(self) -> None:
        self.buffer = bytearray()

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        self.buffer += data
        *lines, rest = bytes(self.buffer).replace(b"\r", b"\n").split(b"\n")
        self.buffer = bytearray(rest)
        out = [m for m in map(self.message, lines) if m]
        if len(self.buffer) > MAX_LINE:
            out += self.flush()
        return out

    def flush(self) -> list[dict[str, Any]]:
        data, self.buffer = bytes(self.buffer), bytearray()
        message = self.message(data)
        return [message] if message else []

    @staticmethod
    def message(data: bytes) -> dict[str, Any] | None:
        if not data.strip():
            return None
        text = data[:MAX_LINE].decode("utf-8", errors="replace").strip()
        if "\ufffd" in text or not text.replace("\t", " ").isprintable():
            return {"text": text, "hex": data[:MAX_LINE].hex(" ")}  # protokół binarny: widać bajty
        return {"text": text}


def serial_lines(device: dict[str, Any], config: dict[str, Any], emit: Emit, ready: Ready) -> None:
    import serial

    lines = Lines()
    try:
        port = serial.Serial(executors.port_of(device), config["baud"], timeout=0.3)
    except serial.SerialException as exc:
        raise DeviceError(f"Nie można otworzyć portu. {executors.BUSY_PORT} ({exc})") from exc
    with port:
        ready()
        while True:
            data = port.read(port.in_waiting or 1)
            for message in lines.feed(data) if data else lines.flush():
                emit(message)


def tcp_lines(device: dict[str, Any], config: dict[str, Any], emit: Emit, ready: Ready) -> None:
    lines = Lines()
    address = discovery.resolve_private(device["address"])
    with socket.create_connection((address, config["port"]), timeout=5) as conn:
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        conn.settimeout(0.5)
        ready()
        while True:
            try:
                data = conn.recv(4096)
            except TimeoutError:
                data = None
            if data == b"":
                raise DeviceError("Urządzenie zamknęło połączenie.")
            for message in lines.feed(data) if data else lines.flush():
                emit(message)


def input_events(source: str) -> Callable[..., None]:
    def run(device: dict[str, Any], config: dict[str, Any], emit: Emit, ready: Ready) -> None:
        path = next((d["address"] for d in discovery.input_devices() if d["key"] == device["key"]), None)
        if path is None:
            raise DeviceError("Urządzenie nie jest podłączone.")
        inputs.listen(path, source, set(config.get("events") or []), emit, ready)

    return run


def changed_fields(old: Any, new: Any) -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        return [k for k in {**old, **new} if old.get(k) != new.get(k)]
    return ["value"]


def poll_change(
    device: dict[str, Any], config: dict[str, Any], emit: Emit, ready: Ready,
    read: Callable[..., Any] | None = None, pause: Callable[[float], None] = time.sleep,
) -> None:
    """Pierwszy odczyt to punkt odniesienia, zgłaszane są dopiero zmiany."""
    op = {**config["request"], "name": "poll", "permission": "read", "params": []}
    call = read or (lambda: executors.run(device, op, {}))
    watch = config.get("watch")

    def watched(value: Any) -> Any:
        found = events.dig(value, watch) if watch else value
        return None if found is events._NOTHING else found

    state = call()
    ready()
    fails = 0
    while True:
        pause(config["interval_s"])
        try:
            fresh = call()
        except DeviceError:
            fails += 1
            if fails >= FAILS:
                raise
            continue
        fails = 0
        if watched(fresh) != watched(state):
            fields = fresh if isinstance(fresh, dict) else {"value": fresh}
            emit({**fields, "changed": changed_fields(state, fresh), "previous": state})
        state = fresh


def presence(device: dict[str, Any], config: dict[str, Any], emit: Emit, ready: Ready) -> None:
    pause = config.get("interval_s") or events.presence_interval(device)
    state = discovery.is_present(device)
    ready()
    while True:
        time.sleep(pause)
        try:
            fresh = discovery.is_present(device)
        except Exception:  # nieudane sprawdzenie to nie odłączenie
            continue
        if fresh != state:
            state = fresh
            emit({"state": "connected" if fresh else "disconnected"})


# ---------------------------------------------------------------- ruch w kamerze

WIDTH, HEIGHT, FPS = 64, 36, 4
#: o tyle (z 255) musi się zmienić jasność punktu, żeby nie był to szum
NOISE = 25
#: pierwsze klatki pomijamy, kamera dobiera wtedy jasność
WARMUP = FPS * 3
#: po tylu spokojnych klatkach następny ruch jest nowym zdarzeniem
QUIET = FPS * 3


class Motion:
    """Porównuje kolejne małe, czarno-białe klatki. Obraz nie jest nigdzie zapisywany ani wysyłany."""

    def __init__(self, area: float) -> None:
        self.area = area
        self.previous: bytes | None = None
        self.seen = 0
        self.quiet = QUIET

    def add(self, frame: bytes) -> float | None:
        previous, self.previous = self.previous, frame
        self.seen += 1
        if previous is None or self.seen <= WARMUP:
            return None
        moved = sum(1 for a, b in zip(previous, frame) if a - b > NOISE or b - a > NOISE)
        percent = 100 * moved / len(frame)
        if percent < self.area:
            self.quiet += 1
            return None
        new, self.quiet = self.quiet >= QUIET, 0
        return round(percent, 1) if new else None


def camera_input(device: dict[str, Any], config: dict[str, Any]) -> list[str]:
    if device["kind"] == "network":
        address = discovery.resolve_private(device["address"])
        url = f"{config['scheme']}://{address}:{config['port']}{config['path']}"
        return [*(["-rtsp_transport", "tcp"] if config["scheme"] == "rtsp" else []), "-i", url]
    if sys.platform == "win32":
        # systemowa nazwa kamery ze ścieżki PnP, jednoznaczna przy kilku takich samych kamerach
        path = str(device["address"]).lower().replace("\\", "#")
        name = f"@device_pnp_\\\\?\\{path}#{{65e8773d-8f56-11d0-a3b9-00a0c9223196}}\\global"
        return ["-f", "dshow", "-i", f"video={name}"]
    if sys.platform.startswith("linux"):
        nodes = sorted(Path("/sys/bus/usb/devices").glob(f"{device['address']}/*/video4linux/video*"))
        if nodes:
            return ["-f", "v4l2", "-i", f"/dev/{nodes[0].name}"]
    raise DeviceError("Tej kamery nie da się odczytać na tym systemie.")


def watch_frames(source: list[str], area: float, emit: Emit, ready: Ready) -> None:
    exe = helpers.find("ffmpeg")
    if not exe:
        raise DeviceError("Wykrywanie ruchu wymaga programu ffmpeg na serwerze XBPM.")
    size = WIDTH * HEIGHT
    process = subprocess.Popen(  # noqa: S603 - stałe opcje i sprawdzony adres, bez powłoki
        [
            exe, "-hide_banner", "-loglevel", "error", "-nostdin", *source, "-an",
            "-vf", f"fps={FPS},scale={WIDTH}:{HEIGHT},format=gray", "-f", "rawvideo", "-",
        ],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    assert process.stdout is not None and process.stderr is not None
    tail: list[bytes] = []
    errors = process.stderr
    reader = threading.Thread(target=lambda: tail.extend(list(errors)[-3:]), daemon=True)
    reader.start()
    motion = Motion(area)
    try:
        while len(frame := process.stdout.read(size)) == size:
            if motion.seen == 0:
                ready()
            if (percent := motion.add(frame)) is not None:
                emit({"motion": percent})
    finally:
        process.kill()
    reader.join(2)
    reason = b" ".join(tail).decode("utf-8", errors="replace").strip()[:300]
    raise DeviceError(f"Kamera przestała wysyłać obraz. {reason}".strip())


def camera_motion(device: dict[str, Any], config: dict[str, Any], emit: Emit, ready: Ready) -> None:
    watch_frames(camera_input(device, config), config["area"], emit, ready)


SOURCES: dict[str, Callable[..., None]] = {
    "serial.lines": serial_lines,
    "tcp.lines": tcp_lines,
    "input.button": input_events("input.button"),
    "input.key": input_events("input.key"),
    "input.scan": input_events("input.scan"),
    "camera.motion": camera_motion,
    "poll.change": poll_change,
    "device.presence": presence,
}


def main() -> None:
    job = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
    lock = threading.Lock()

    def write(data: dict[str, Any]) -> None:
        with lock:
            sys.stdout.buffer.write(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()

    def until_closed() -> None:
        sys.stdin.buffer.read()
        os._exit(0)  # XBPM zakończył pracę: nie zostawiamy zajętego urządzenia

    threading.Thread(target=until_closed, daemon=True).start()
    source = job["source"]
    try:
        SOURCES[source["type"]](
            job["device"], source["config"], lambda m: write({"message": m}), lambda: write({"ready": True})
        )
        write({"error": "Nasłuch zakończył się."})
    except Exception as exc:
        write({"error": str(exc)[:500] or exc.__class__.__name__})
    os._exit(1)


if __name__ == "__main__":
    main()
