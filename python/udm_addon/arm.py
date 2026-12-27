# SPDX-License-Identifier: Apache-2.0
"""Ramię 4 serwa: kinematyka, łącze (port szeregowy, TCP, symulator) i planowanie ruchu.

Układ blatu: początek w osi obrotu podstawy na blacie, ``x`` do przodu, ``y`` w lewo, ``z`` w górę, w milimetrach.
Wymiary i zakresy podaje samo urządzenie (komenda ``config``), więc jedynym źródłem prawdy jest ``config.h``.
"""

from __future__ import annotations

import math
import os
import socket
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_PORT = 4520
BAUD = 115200
#: niżej chwytak nie zjeżdża: blat
MIN_Z = 3.0
#: co tyle milimetrów jest punkt na odcinku prostym
STEP = 8.0
LINE_SPEED = 30.0
JOINTS = ("base", "shoulder", "elbow")


class DeviceError(RuntimeError):
    pass


class Unreachable(DeviceError):
    pass


@dataclass(frozen=True)
class Geometry:
    linkage: bool = True
    base_h: float = 55.0
    shoulder_r: float = 0.0
    upper: float = 80.0
    fore: float = 80.0
    tool: float = 60.0
    tool_z: float = -15.0
    base: tuple[float, float] = (-90.0, 90.0)
    shoulder: tuple[float, float] = (0.0, 150.0)
    elbow: tuple[float, float] = (-90.0, 45.0)
    speed: float = 60.0
    home: tuple[float, float, float] = (0.0, 100.0, 0.0)

    def config_line(self) -> str:
        """Odpowiedź na ``config``, tak jak w firmware."""
        pair = lambda v: f"{v[0]:.1f}:{v[1]:.1f}"  # noqa: E731
        return (
            f"ok linkage={int(self.linkage)} base_h={self.base_h:.1f} shoulder_r={self.shoulder_r:.1f} "
            f"upper={self.upper:.1f} fore={self.fore:.1f} tool={self.tool:.1f} tool_z={self.tool_z:.1f} "
            f"base={pair(self.base)} shoulder={pair(self.shoulder)} elbow={pair(self.elbow)} "
            f"speed={self.speed:.1f} home={':'.join(f'{v:.1f}' for v in self.home)}"
        )


def parse_fields(reply: str) -> dict[str, str]:
    return dict(part.split("=", 1) for part in reply.split()[1:] if "=" in part)


def geometry_from(reply: str) -> Geometry:
    f = parse_fields(reply)
    try:
        numbers = {k: float(f[k]) for k in ("base_h", "shoulder_r", "upper", "fore", "tool", "tool_z", "speed")}
        ranges = {k: tuple(float(v) for v in f[k].split(":")) for k in (*JOINTS, "home")}
        geometry = Geometry(linkage=f["linkage"] == "1", **numbers, **ranges)  # type: ignore[arg-type]
    except (KeyError, ValueError, TypeError) as exc:
        raise DeviceError(f"Ramię podało niepoprawną konfigurację: {reply[:200]}") from exc
    if geometry.upper <= 0 or geometry.fore <= 0 or geometry.speed <= 0:
        raise DeviceError("Długości ramienia i prędkość w config.h muszą być większe od zera.")
    return geometry


# ---------------------------------------------------------------- kinematyka


def forward(g: Geometry, base: float, shoulder: float, elbow: float) -> tuple[float, float, float]:
    """Pozycja punktu chwytu dla kątów komend."""
    s = math.radians(shoulder)
    f = math.radians(elbow if g.linkage else shoulder + elbow)
    fore = g.fore if g.linkage else g.fore + g.tool
    r = g.shoulder_r + g.upper * math.cos(s) + fore * math.cos(f) + (g.tool if g.linkage else 0)
    z = g.base_h + g.upper * math.sin(s) + fore * math.sin(f) + (g.tool_z if g.linkage else 0)
    b = math.radians(base)
    return r * math.cos(b), r * math.sin(b), z


def inverse(g: Geometry, x: float, y: float, z: float) -> tuple[float, float, float]:
    """Kąty ``(base, shoulder, elbow)`` z łokciem u góry albo ``Unreachable`` z powodem."""
    where = f"x={x:.0f} y={y:.0f} z={z:.0f} mm"
    base = math.degrees(math.atan2(y, x))
    if not g.base[0] - 0.05 <= base <= g.base[1] + 0.05:
        raise Unreachable(f"Poza zasięgiem obrotu podstawy ({where}).")
    fore = g.fore if g.linkage else g.fore + g.tool
    r = math.hypot(x, y) - g.shoulder_r - (g.tool if g.linkage else 0)
    h = z - g.base_h - (g.tool_z if g.linkage else 0)
    cosine = (r * r + h * h - g.upper**2 - fore**2) / (2 * g.upper * fore)
    if cosine > 1.000001:
        raise Unreachable(f"Za daleko ({where}).")
    if cosine < -1.000001:
        raise Unreachable(f"Za blisko podstawy ({where}).")
    bend = -math.acos(max(-1.0, min(1.0, cosine)))
    s = math.atan2(h, r) - math.atan2(fore * math.sin(bend), g.upper + fore * math.cos(bend))
    shoulder = math.degrees(s)
    elbow = math.degrees(s + bend if g.linkage else bend)
    for name, value, (low, high) in (("barku", shoulder, g.shoulder), ("łokcia", elbow, g.elbow)):
        if not low - 0.05 <= value <= high + 0.05:
            raise Unreachable(f"Poza zakresem {name} ({where}).")

    def clamp(value: float, bounds: tuple[float, float]) -> float:
        return round(max(bounds[0], min(bounds[1], value)), 1)

    return clamp(base, g.base), clamp(shoulder, g.shoulder), clamp(elbow, g.elbow)


def reachable(g: Geometry, x: float, y: float, heights: tuple[float, ...]) -> bool:
    try:
        for z in heights:
            inverse(g, x, y, z)
    except Unreachable:
        return False
    return True


# ---------------------------------------------------------------- planowanie


def line(g: Geometry, start: tuple[float, ...], end: tuple[float, ...]) -> list[dict[str, Any]]:
    """Odcinek prosty jako punkty co ``STEP`` mm. Ostatni punkt hamuje łagodnie."""
    distance = math.dist(start, end)
    count = max(1, math.ceil(distance / STEP))
    out = []
    for i in range(1, count + 1):
        point = [a + (b - a) * i / count for a, b in zip(start, end)]
        out.append({"do": "move", "angles": inverse(g, *point), "ease": i == count, "speed": LINE_SPEED})
    return out


def goto(
    g: Geometry, angles: tuple[float, float, float], target: tuple[float, float, float], safe_z: float
) -> list[dict[str, Any]]:
    """Kroki z obecnych kątów do punktu. Poziomo ramię jedzie tylko na bezpiecznej wysokości."""
    if target[2] < MIN_Z:
        raise Unreachable(f"Wysokość poniżej {MIN_Z:.0f} mm to blat.")
    now = forward(g, *angles)
    end_angles = inverse(g, *target)  # najpierw cel: nie ruszamy się, gdy jest poza zasięgiem
    if math.hypot(now[0] - target[0], now[1] - target[1]) <= 3:
        try:
            return line(g, now, target)
        except Unreachable:
            return [{"do": "move", "angles": end_angles, "ease": True, "speed": g.speed}]
    steps: list[dict[str, Any]] = []
    if now[2] < safe_z - 1:
        up = (now[0], now[1], safe_z)
        try:
            steps += line(g, now, up)
        except Unreachable:
            pass  # z tego miejsca nie da się pionowo w górę: ruch stawami od razu nad cel
    above = (target[0], target[1], max(target[2], safe_z))
    steps.append({"do": "move", "angles": inverse(g, *above), "ease": True, "speed": g.speed})
    if target[2] < above[2]:
        steps += line(g, above, target)
    return steps


def end_of(steps: list[dict[str, Any]], angles: tuple[float, float, float]) -> tuple[float, float, float]:
    return next((s["angles"] for s in reversed(steps) if s["do"] == "move"), angles)


def pick_steps(
    g: Geometry, angles: tuple[float, float, float], x: float, y: float, grasp_z: float, safe_z: float
) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = [{"do": "grip", "value": 100}]
    steps += goto(g, angles, (x, y, grasp_z), safe_z)
    steps.append({"do": "grip", "value": 0})
    steps += line(g, (x, y, grasp_z), (x, y, safe_z))
    return steps


def place_steps(
    g: Geometry, angles: tuple[float, float, float], x: float, y: float, grasp_z: float, safe_z: float
) -> list[dict[str, Any]]:
    steps = goto(g, angles, (x, y, grasp_z), safe_z)
    steps.append({"do": "grip", "value": 100})
    steps += line(g, (x, y, grasp_z), (x, y, safe_z))
    return steps


# ---------------------------------------------------------------- łącza


class SerialLink:
    """DTR i RTS wyłączone przed otwarciem, żeby samo połączenie nie restartowało płytki."""

    def __init__(self, port: str, baud: int = BAUD) -> None:
        import serial

        self.port = serial.Serial()
        self.port.port = port
        self.port.baudrate = baud
        self.port.timeout = 0.1
        self.port.write_timeout = 2
        self.port.dtr = False
        self.port.rts = False
        try:
            self.port.open()
        except (serial.SerialException, OSError) as exc:
            raise DeviceError(f"Nie można otworzyć portu {port}. Może zajmuje go inny program ({exc}).") from exc

    def request(self, command: str, timeout: float = 2.0) -> str:
        self.port.reset_input_buffer()
        self.port.write((command + "\n").encode("ascii"))
        deadline = time.monotonic() + timeout
        data = bytearray()
        while time.monotonic() < deadline:
            data += self.port.read(self.port.in_waiting or 1)
            while b"\n" in data:
                row, _, rest = bytes(data).partition(b"\n")
                data = bytearray(rest)
                text = row.decode("ascii", errors="replace").strip()
                if text.split(" ")[0] in ("ok", "err"):  # komunikaty startowe płytki pomijamy
                    return text
        raise DeviceError("Ramię nie odpowiada.")

    def close(self) -> None:
        self.port.close()


class TcpLink:
    def __init__(self, host: str, port: int) -> None:
        try:
            self.conn = socket.create_connection((host, port), timeout=3)
        except OSError as exc:
            raise DeviceError(f"Ramię pod adresem {host}:{port} nie odpowiada: {exc}") from exc
        self.file = self.conn.makefile("rb")

    def request(self, command: str, timeout: float = 2.0) -> str:
        try:
            self.conn.settimeout(timeout)
            self.conn.sendall((command + "\n").encode("ascii"))
            row = self.file.readline()
        except OSError as exc:
            raise DeviceError(f"Ramię nie odpowiada: {exc}") from exc
        if not row:
            raise DeviceError("Ramię zamknęło połączenie.")
        return row.decode("ascii", errors="replace").strip()

    def close(self) -> None:
        self.file.close()
        self.conn.close()


@contextmanager
def locked(path: Path, timeout: float = 30.0) -> Iterator[None]:
    """Blokada między procesami (serwer MCP, XBPM). System zwalnia ją sam, gdy proces zginie."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")  # noqa: SIM115
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise DeviceError("Urządzenie jest teraz zajęte innym działaniem. Spróbuj za chwilę.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


# ---------------------------------------------------------------- sterowanie


def stop_mark(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def request_stop(path: Path) -> None:
    """Przerywa trwający ruch, który prowadzi inny proces (port ma otwarty on, nie my)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(uuid.uuid4().hex, encoding="utf-8")


class Arm:
    def __init__(self, link: Any, stop_path: Path) -> None:
        self.link = link
        self.stop_path = stop_path
        self.mark = stop_mark(stop_path)
        if hasattr(link, "should_stop"):
            link.should_stop = self._stopped
        self._handshake()
        self.geometry = geometry_from(self.ask("config"))

    def _handshake(self) -> None:
        # płytka mogła się właśnie zrestartować: kilka prób przez parę sekund
        deadline = time.monotonic() + 4
        while True:
            try:
                reply = self.link.request("id", 1.0)
                if reply.startswith("ok id=xbpm-arm"):
                    return
                if reply.startswith("ok"):
                    raise DeviceError("To urządzenie nie jest ramieniem z firmware XBPM.")
            except DeviceError as exc:
                if "nie jest ramieniem" in str(exc) or time.monotonic() > deadline:
                    raise
            if time.monotonic() > deadline:
                raise DeviceError("Ramię nie odpowiada na komendę id. Czy wgrano firmware XBPM?")

    def ask(self, command: str) -> str:
        reply = self.link.request(command)
        if reply.startswith("err limit"):
            f = parse_fields(reply)
            raise Unreachable(f"Ramię odmówiło: {f.get('joint')} poza zakresem {f.get('min')} do {f.get('max')}.")
        if not reply.startswith("ok"):
            raise DeviceError(f"Ramię odrzuciło komendę „{command}”: {reply}")
        return reply

    def state(self) -> dict[str, Any]:
        f = parse_fields(self.ask("state"))
        try:
            angles = tuple(float(f[n]) for n in JOINTS)
            grip, moving = float(f["grip"]), f["moving"] == "1"
        except (KeyError, ValueError) as exc:
            raise DeviceError("Ramię podało niepoprawny stan.") from exc
        return {"angles": angles, "grip": grip, "moving": moving, "known": f.get("known", "1") == "1"}

    def stop(self) -> None:
        self.ask("stop")

    def _stopped(self) -> bool:
        return stop_mark(self.stop_path) != self.mark

    def _wait(self, reply: str) -> None:
        duration = float(parse_fields(reply).get("t", 0)) / 1000
        deadline = time.monotonic() + duration + 3
        while duration > 0:
            if self._stopped():
                self.stop()
                raise DeviceError("Ruch zatrzymano.")
            if not self.state()["moving"]:
                return
            if time.monotonic() > deadline:
                self.stop()
                raise DeviceError("Ramię nie skończyło ruchu w oczekiwanym czasie, zatrzymane.")
            time.sleep(0.02)

    def run(self, steps: list[dict[str, Any]]) -> None:
        for step in steps:
            if self._stopped():
                self.stop()
                raise DeviceError("Ruch zatrzymano.")
            if step["do"] == "grip":
                self._wait(self.ask(f"grip {step['value']:.0f}"))
            else:
                angles = " ".join(f"{n}={v:.1f}" for n, v in zip(JOINTS, step["angles"]))
                self._wait(self.ask(f"move {angles} speed={step['speed']:.0f} ease={int(step['ease'])}"))

    def home(self) -> None:
        self._wait(self.ask("home"))

    def park(self) -> None:
        """Odsuwa ramię w bok, żeby nie zasłaniało blatu kamerze."""
        g = self.geometry
        self.run([{"do": "move", "angles": (g.base[1], g.home[1], g.home[2]), "ease": True, "speed": g.speed}])
