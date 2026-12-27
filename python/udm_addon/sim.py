# SPDX-License-Identifier: Apache-2.0
"""Symulator ramienia: ten sam protokół co firmware, prosty świat z klockami i sztuczna kamera.

Jako urządzenie UDM „Symulator ramienia” działa bez uruchamiania czegokolwiek i udaje ramię ACEBOTT QD022
z firmware producenta. Osobno można go wystawić w sieci (HTTP jak płytka, TCP albo port szeregowy z protokołem
naszego szkicu):

    python python/udm_addon/sim.py --http 8080 --block red:120:40
    python python/udm_addon/sim.py --tcp 4520
    python python/udm_addon/sim.py --serial COM7

Poza protokołem rozumie ``frame`` (obraz, w HTTP ``/frame``), ``block kolor x y`` i ``reset``.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import socketserver
import sys
import threading
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

if __package__ in (None, ""):
    _ADDON = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(_ADDON / "python")]
    sys.path.append(str(_ADDON / "site"))

from udm_addon import acebott, arm

COLOURS = {"red": (210, 40, 40), "green": (40, 165, 70), "blue": (40, 80, 200), "yellow": (230, 200, 30)}
BLOCK = 25.0
#: o tyle w poziomie może chybić chwytak, żeby jeszcze złapać klocek
GRAB = 12.0
TABLE = (205, 205, 200)
WIDTH, HEIGHT = 640, 480
#: kamera nad i za podstawą, patrzy w dół na blat
CAMERA = (20.0, 0.0, 450.0)
TARGET = (150.0, 0.0, 0.0)
FIELD_OF_VIEW = 62.0

DEFAULT_BLOCKS = [{"color": "red", "x": 120.0, "y": 40.0}, {"color": "blue", "x": 130.0, "y": -45.0}]


def _sub(a: Any, b: Any) -> tuple[float, ...]:
    return tuple(i - j for i, j in zip(a, b))


def _unit(a: tuple[float, ...]) -> tuple[float, ...]:
    size = math.hypot(*a)
    return tuple(i / size for i in a)


def _cross(a: Any, b: Any) -> tuple[float, float, float]:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


FORWARD = _unit(_sub(TARGET, CAMERA))
RIGHT = _unit(_cross(FORWARD, (0, 0, 1)))
DOWN = _cross(FORWARD, RIGHT)
FOCAL = WIDTH / 2 / math.tan(math.radians(FIELD_OF_VIEW / 2))


def project(point: tuple[float, float, float]) -> tuple[float, float]:
    """Punkt w milimetrach na piksel obrazu kamery symulatora."""
    d = _sub(point, CAMERA)
    depth = sum(a * b for a, b in zip(d, FORWARD))
    u = WIDTH / 2 + FOCAL * sum(a * b for a, b in zip(d, RIGHT)) / depth
    v = HEIGHT / 2 + FOCAL * sum(a * b for a, b in zip(d, DOWN)) / depth
    return u, v


class Canvas:
    def __init__(self) -> None:
        self.data = bytearray(bytes(TABLE) * (WIDTH * HEIGHT))

    def polygon(self, points: list[tuple[float, float]], colour: tuple[int, int, int]) -> None:
        ys = [p[1] for p in points]
        for y in range(max(0, int(min(ys))), min(HEIGHT, int(max(ys)) + 1)):
            row = y + 0.5
            crossings = sorted(
                a[0] + (row - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                for a, b in zip(points, points[1:] + points[:1])
                if (a[1] <= row) != (b[1] <= row)
            )
            for left, right in zip(crossings[::2], crossings[1::2]):
                first, last = max(0, math.ceil(left - 0.5)), min(WIDTH, math.floor(right - 0.5) + 1)
                if last > first:
                    start = (y * WIDTH + first) * 3
                    self.data[start : start + (last - first) * 3] = bytes(colour) * (last - first)

    def stroke(self, a: tuple[float, float], b: tuple[float, float], width: float, colour: tuple[int, int, int]) -> None:
        dx, dy = b[0] - a[0], b[1] - a[1]
        size = math.hypot(dx, dy) or 1
        ox, oy = -dy / size * width / 2, dx / size * width / 2
        self.polygon([(a[0] + ox, a[1] + oy), (b[0] + ox, b[1] + oy), (b[0] - ox, b[1] - oy), (a[0] - ox, a[1] - oy)], colour)


class Sim:
    """Stan ramienia i klocków. ``instant``: ruchy kończą się od razu (symulator w UDM i testy)."""

    def __init__(
        self, state: dict[str, Any] | None = None, *, instant: bool = False,
        geometry: arm.Geometry | None = None, clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.g = geometry or arm.Geometry()
        self.instant = instant
        self.clock = clock
        self.lock = threading.RLock()
        self.load(state or {})

    def load(self, state: dict[str, Any]) -> None:
        self.fresh = not state.get("pose")
        self.pose = list(state.get("pose") or [*self.g.home, 100.0])
        self.blocks = [dict(b) for b in state.get("blocks", DEFAULT_BLOCKS)]
        self.holding: int | None = state.get("holding")
        self.motion: dict[str, Any] | None = None

    def save(self) -> dict[str, Any]:
        with self.lock:
            self._advance()
            return {"pose": self.pose, "blocks": self.blocks, "holding": self.holding}

    # -------------------------------------------------------- ruch i klocki

    def tip(self) -> tuple[float, float, float]:
        return arm.forward(self.g, *self.pose[:3])

    def _advance(self) -> None:
        if not self.motion:
            return
        m = self.motion
        t = min(1.0, (self.clock() - m["start"]) / m["time"])
        k = t * t * (3 - 2 * t) if m["ease"] else t
        self.pose = [a + (b - a) * k for a, b in zip(m["from"], m["to"])]
        self._carry()
        if t >= 1.0:
            self.pose = list(m["to"])
            self.motion = None
            self._settle()

    def _carry(self) -> None:
        if self.holding is not None:
            x, y, z = self.tip()
            self.blocks[self.holding] |= {"x": round(x, 1), "y": round(y, 1), "z": round(max(0.0, z - BLOCK / 2), 1)}

    def _settle(self) -> None:
        """Koniec ruchu: zamknięty chwytak przy klocku go łapie, otwarty puszcza na blat."""
        x, y, z = self.tip()
        grip = self.pose[3]
        if grip <= 50 and self.holding is None and z <= BLOCK + 3:
            near = [(math.hypot(b["x"] - x, b["y"] - y), i) for i, b in enumerate(self.blocks)]
            if near and min(near)[0] <= GRAB:
                self.holding = min(near)[1]
        elif grip > 50 and self.holding is not None:
            self.blocks[self.holding] |= {"x": round(x, 1), "y": round(y, 1), "z": 0.0}
            self.holding = None
        self._carry()

    def _start(self, target: list[float], speed: float, ease: bool) -> str:
        longest = max(abs(a - b) for a, b in zip(self.pose[:3], target[:3]))
        seconds = longest / speed * (1.5 if ease else 1.0)
        if target[3] != self.pose[3]:
            seconds = max(seconds, 0.5)
        if self.instant or seconds <= 0:
            self.pose, self.motion = target, None
            self._settle()
            return "ok t=0"
        self.motion = {"from": self.pose, "to": target, "start": self.clock(), "time": seconds, "ease": ease}
        return f"ok t={int(seconds * 1000)}"

    # -------------------------------------------------------- protokół

    def handle(self, line: str) -> str:
        words = line.split()
        if not words:
            return "err syntax"
        with self.lock:
            self._advance()
            try:
                return self._command(words[0], words[1:])
            except (ValueError, KeyError, IndexError):
                return "err syntax"

    def _command(self, word: str, rest: list[str]) -> str:
        g = self.g
        bounds = [("base", g.base), ("shoulder", g.shoulder), ("elbow", g.elbow), ("grip", (0.0, 100.0))]

        def limit(joint: int) -> str:
            name, (low, high) = bounds[joint]
            return f"err limit joint={name} min={low:.1f} max={high:.1f}"

        if word == "id":
            return "ok id=xbpm-arm proto=1 fw=sim"
        if word == "config":
            return g.config_line()
        if word == "state":
            p = self.pose
            return f"ok base={p[0]:.1f} shoulder={p[1]:.1f} elbow={p[2]:.1f} grip={p[3]:.0f} moving={int(bool(self.motion))}"
        if word == "stop":
            self.motion = None
            return "ok"
        if word == "home":
            return self._start([*g.home, self.pose[3]], g.speed, True)
        if word in ("open", "close", "grip"):
            value = float(rest[0]) if word == "grip" else (100.0 if word == "open" else 0.0)
            if not 0 <= value <= 100:
                return limit(3)
            return self._start([*self.pose[:3], value], g.speed, True)
        if word == "move":
            target, speed, ease, given = list(self.pose), g.speed, True, 0
            for part in rest:
                name, value = part.split("=", 1)
                number = float(value)
                if not math.isfinite(number):
                    return "err syntax"
                if name == "speed":
                    speed = max(1.0, min(g.speed, number))
                    continue
                if name == "ease":
                    ease = number != 0
                    continue
                joint = arm.JOINTS.index(name)
                low, high = bounds[joint][1]
                if not low <= number <= high:
                    return limit(joint)
                target[joint] = number
                given += 1
            return self._start(target, speed, ease) if given else "err syntax"
        if word == "frame":
            pixels = base64.b64encode(zlib.compress(self.render(), 1)).decode("ascii")
            return f"ok w={WIDTH} h={HEIGHT} data={pixels}"
        if word == "block":
            colour, x, y = rest[0], float(rest[1]), float(rest[2])
            if colour not in COLOURS or not (math.isfinite(x) and math.isfinite(y)):
                return "err syntax"
            self.blocks = [b for b in self.blocks if b["color"] != colour]
            self.holding = None
            self.blocks.append({"color": colour, "x": x, "y": y})
            return "ok"
        if word == "reset":
            self.load({})
            return "ok"
        return "err unknown"

    # -------------------------------------------------------- kamera

    def render(self) -> bytes:
        """Obraz RGB ``WIDTH``×``HEIGHT``: blat, klocki, ramię."""
        canvas = Canvas()
        for block in sorted(self.blocks, key=lambda b: math.dist((b["x"], b["y"], b.get("z", 0)), CAMERA), reverse=True):
            colour = COLOURS[block["color"]]
            shade = tuple(int(c * 0.72) for c in colour)
            x, y, z, h = block["x"], block["y"], block.get("z", 0.0), BLOCK / 2
            corners = [(x - h, y - h), (x + h, y - h), (x + h, y + h), (x - h, y + h)]
            for a, b in zip(corners, corners[1:] + corners[:1]):
                normal = ((a[0] + b[0]) / 2 - x, (a[1] + b[1]) / 2 - y)
                # widać tylko ściany zwrócone do kamery
                if normal[0] * (CAMERA[0] - (a[0] + b[0]) / 2) + normal[1] * (CAMERA[1] - (a[1] + b[1]) / 2) > 0:
                    canvas.polygon([project((*a, z)), project((*b, z)), project((*b, z + BLOCK)), project((*a, z + BLOCK))], shade)
            canvas.polygon([project((*c, z + BLOCK)) for c in corners], colour)
        g, p = self.g, self.pose
        b, s = math.radians(p[0]), math.radians(p[1])
        r = g.shoulder_r
        shoulder = (r * math.cos(b), r * math.sin(b), g.base_h)
        r += g.upper * math.cos(s)
        elbow = (r * math.cos(b), r * math.sin(b), g.base_h + g.upper * math.sin(s))
        tip = self.tip()
        for a, c in ((shoulder, elbow), (elbow, tip)):
            canvas.stroke(project(a), project(c), 9, (90, 90, 95))
        u, v = project(tip)
        canvas.polygon([(u - 5, v - 5), (u + 5, v - 5), (u + 5, v + 5), (u - 5, v + 5)], (20, 20, 20))
        return bytes(canvas.data)


class Board:
    """Płytka z firmware producenta (szkic APP albo Web): te same ``val``, te same pułapki."""

    def __init__(self, world: Sim, settings: dict[str, float] | None = None) -> None:
        self.world = world
        self.settings = {**acebott.SETTINGS, **(settings or {})}
        world.g = acebott.geometry(self.settings)
        if world.fresh:
            world.pose = [*world.g.home, 100.0]
            world.fresh = False
        self.servo = acebott.servo_of(self.settings, *world.pose[:3])
        closed, opened = self.settings["claw_closed"], self.settings["claw_open"]
        self.claw = closed + (opened - closed) * world.pose[3] / 100
        self.log: list[tuple[int, list[int]]] = []

    def get(self, path: str, timeout: float = 4.0) -> bytes:
        url = urlsplit(path)
        if url.path == "/frame":
            return self.world.render()
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path != "/control" or "var" not in query or "val" not in query:
            raise arm.DeviceError("Ramię odpowiedziało kodem HTTP 404.")
        with self.world.lock:
            val = int(query["val"])
            s = [int(float(query.get(f"s{i}", 0))) for i in (1, 2, 3)]
            # s4 jest czytane tylko, gdy nie ma s1, s2 ani s3
            claw = int(float(query.get("s4", 0))) if not {"s1", "s2", "s3"} & set(query) else 0
            self.log.append((val, [*s, claw]))
            if val == 100:
                return b"-8,-8,-8"
            self._apply(val, s, claw)
        return b""

    def _apply(self, val: int, s: list[int], claw: int) -> None:
        if val in (21, 22, 23, 25, 26, 27):
            joint = (val - 21) % 4
            target = max(0, min(180, s[joint]))
            pair = list(self.servo)
            pair[joint] = target
            # ruch natychmiastowy firmware odrzuca, gdy według niego chwytak zszedłby pod blat
            if val >= 25 and joint and not acebott.allowed(pair[1], pair[2]):
                return
            self.servo = pair
        elif val in (24, 28):
            self.claw = max(90, min(180, claw)) if val == 28 else claw
        else:
            return
        center = self.settings["base_center"]
        closed, opened = self.settings["claw_closed"], self.settings["claw_open"]
        percent = 100 * (self.claw - closed) / ((opened - closed) or 1)
        self.world.pose = [
            self.servo[0] - center, 180.0 - self.servo[1], self.servo[2] - 180.0, max(0.0, min(100.0, percent)),
        ]
        self.world._settle()


def http_server(board: Board, port: int, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            try:
                body = board.get(self.path)
            except (arm.DeviceError, ValueError):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    return ThreadingHTTPServer((host, port), Handler)


class Link:
    """Łącze do symulatora w tym samym procesie."""

    def __init__(self, sim: Sim) -> None:
        self.sim = sim

    def request(self, command: str, timeout: float = 2.0) -> str:
        return self.sim.handle(command)

    def close(self) -> None:
        pass


def load_world(path: Path) -> Sim:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    return Sim(state, instant=True)


def tcp_server(sim: Sim, port: int, host: str = "127.0.0.1") -> socketserver.ThreadingTCPServer:
    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            for row in self.rfile:
                reply = sim.handle(row[:200].decode("ascii", errors="replace").strip())
                self.wfile.write((reply + "\n").encode("ascii"))

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True

    return Server((host, port), Handler)


def serve_stream(sim: Sim, stream: Any) -> None:
    """Protokół na porcie szeregowym (albo czymkolwiek z ``readline`` i ``write``). Pusty odczyt przy braku
    danych nie kończy pracy, ``None`` tak."""
    while True:
        row = stream.readline()
        if row is None:
            return
        if text := row.decode("ascii", errors="replace").strip():
            stream.write((sim.handle(text) + "\n").encode("ascii"))


def main() -> None:
    parser = argparse.ArgumentParser(description="XBPM UDM arm simulator")
    parser.add_argument("--http", type=int, default=8080, help="port of the simulated ACEBOTT board (default 8080)")
    parser.add_argument("--tcp", type=int, help="line protocol of our sketch on this TCP port (4520) instead")
    parser.add_argument("--serial", help="serve on a serial port instead of TCP")
    parser.add_argument("--host", default="127.0.0.1", help="listen address, 0.0.0.0 for the local network")
    parser.add_argument("--block", action="append", metavar="COLOR:X:Y", help="block position in mm")
    args = parser.parse_args()
    sim = Sim()
    if args.block:
        sim.blocks = []
        for item in args.block:
            colour, x, y = item.split(":")
            if sim.handle(f"block {colour} {x} {y}") != "ok":
                parser.error(f"bad block: {item}")
    if args.serial:
        import serial

        print(f"Simulator on {args.serial}, Ctrl+C to stop")
        with serial.Serial(args.serial, arm.BAUD, timeout=0.2) as port:
            serve_stream(sim, port)
        return
    port = args.tcp or args.http
    make = (lambda: tcp_server(sim, port, args.host)) if args.tcp else (lambda: http_server(Board(sim), port, args.host))
    with make() as server:
        print(f"Simulator on {args.host}:{port}, Ctrl+C to stop", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
