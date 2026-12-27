# SPDX-License-Identifier: Apache-2.0
"""Pojedyncza klatka, kolorowe obiekty i homografia obraz → blat. Zwykły Python, bez bibliotek do obrazu.

Klatka żyje tylko w pamięci na czas operacji. Współrzędne obrazu są znormalizowane (0 do 1), więc kalibracja
nie zależy od rozdzielczości przy tych samych proporcjach.
"""

from __future__ import annotations

import math
import struct
import subprocess
import zlib
from typing import Any

from udm_addon import helpers, listen
from udm_addon.arm import DeviceError

#: klatki pomijane, kamera w tym czasie dobiera jasność
WARMUP = 8
COLOURS = ("red", "green", "blue", "yellow")
#: zakresy odcieni w stopniach
HUES = {"red": ((0, 14), (342, 360)), "yellow": ((40, 68),), "green": ((80, 165),), "blue": ((190, 255),)}
MIN_SATURATION, MIN_VALUE = 0.5, 0.25
#: obiekt mniejszy albo większy od tego ułamka obrazu to szum albo tło
MIN_SHARE, MAX_SHARE = 0.0004, 0.15


class Frame:
    def __init__(self, width: int, height: int, rgb: bytes) -> None:
        if len(rgb) != width * height * 3:
            raise DeviceError("Kamera przysłała niepełny obraz.")
        self.width, self.height, self.rgb = width, height, rgb

    def png(self) -> bytes:
        stride = self.width * 3
        rows = b"".join(b"\x00" + self.rgb[y * stride : (y + 1) * stride] for y in range(self.height))

        def chunk(kind: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")


def parse_ppm(data: bytes) -> Frame:
    parts = data.split(b"\n", 3)
    try:
        if parts[0] != b"P6" or parts[2].strip() != b"255":
            raise ValueError
        width, height = (int(v) for v in parts[1].split())
        return Frame(width, height, parts[3][: width * height * 3])
    except (ValueError, IndexError):
        raise DeviceError("Kamera nie dała obrazu.") from None


def capture(camera: dict[str, Any]) -> Frame:
    """Jedna klatka z kamery USB albo sieciowej przez ffmpeg, najwyżej 640 punktów szerokości."""
    exe = helpers.find("ffmpeg")
    if not exe:
        raise DeviceError("Zdjęcie z kamery wymaga programu ffmpeg na serwerze XBPM.")
    source = listen.camera_input(camera, camera.get("config") or {})
    command = [
        exe, "-hide_banner", "-loglevel", "error", "-nostdin", *source, "-an",
        "-vf", f"select=gte(n\\,{WARMUP}),scale=min(640\\,iw):-2", "-frames:v", "1",
        "-f", "image2pipe", "-vcodec", "ppm", "-",
    ]
    try:
        done = subprocess.run(  # noqa: S603 - stałe opcje i sprawdzony adres, bez powłoki
            command, stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise DeviceError("Kamera nie przysłała obrazu w 30 sekund.") from None
    if done.returncode or not done.stdout:
        reason = done.stderr.decode("utf-8", errors="replace").strip()[-300:]
        raise DeviceError(f"Nie udało się zrobić zdjęcia. Może kamerę zajmuje inny program albo wyzwalacz ruchu. {reason}".strip())
    return parse_ppm(done.stdout)


def _colour_of(r: int, g: int, b: int) -> str | None:
    high, low = max(r, g, b), min(r, g, b)
    if high < MIN_VALUE * 255 or high - low < MIN_SATURATION * high:
        return None
    spread = high - low
    if high == r:
        hue = 60 * ((g - b) / spread) % 360
    elif high == g:
        hue = 60 * ((b - r) / spread) + 120
    else:
        hue = 60 * ((r - g) / spread) + 240
    for name, ranges in HUES.items():
        if any(a <= hue <= z for a, z in ranges):
            return name
    return None


def find_blobs(frame: Frame, colour: str | None = None) -> list[dict[str, Any]]:
    """Spójne plamy koloru, największe pierwsze: ``{color, u, v, width, height, share}``."""
    step = 2 if frame.width > 400 else 1
    w, h = frame.width // step, frame.height // step
    rgb = frame.rgb
    mask: list[str | None] = [None] * (w * h)
    cache: dict[bytes, str | None] = {}
    for y in range(h):
        row = y * step * frame.width * 3
        for x in range(w):
            at = row + x * step * 3
            pixel = rgb[at : at + 3]
            if pixel not in cache:
                name = _colour_of(*pixel)
                cache[pixel] = name if colour is None or name == colour else None
            mask[y * w + x] = cache[pixel]
    out = []
    for start, name in enumerate(mask):
        if name is None:
            continue
        stack, count, sum_x, sum_y = [start], 0, 0, 0
        mask[start] = None
        low_x = high_x = start % w
        low_y = high_y = start // w
        while stack:
            at = stack.pop()
            x, y = at % w, at // w
            count += 1
            sum_x += x
            sum_y += y
            low_x, high_x = min(low_x, x), max(high_x, x)
            low_y, high_y = min(low_y, y), max(high_y, y)
            for near, inside in ((at - 1, x > 0), (at + 1, x < w - 1), (at - w, y > 0), (at + w, y < h - 1)):
                if inside and mask[near] == name:
                    mask[near] = None
                    stack.append(near)
        share = count / (w * h)
        if MIN_SHARE <= share <= MAX_SHARE:
            out.append({
                "color": name,
                "u": (sum_x / count + 0.5) / w,
                "v": (sum_y / count + 0.5) / h,
                "width": (high_x - low_x + 1) / w,
                "height": (high_y - low_y + 1) / h,
                "share": share,
            })
    out.sort(key=lambda b: b["share"], reverse=True)
    return out[:20]


# ---------------------------------------------------------------- homografia


def _solve(matrix: list[list[float]], values: list[float]) -> list[float]:
    n = len(values)
    rows = [[*matrix[i], values[i]] for i in range(n)]
    for column in range(n):
        pivot = max(range(column, n), key=lambda r: abs(rows[r][column]))
        if abs(rows[pivot][column]) < 1e-9:
            raise DeviceError("Punkty kalibracji leżą prawie na jednej linii albo się powtarzają. Wskaż inne.")
        rows[column], rows[pivot] = rows[pivot], rows[column]
        for r in range(column + 1, n):
            factor = rows[r][column] / rows[column][column]
            rows[r] = [a - factor * b for a, b in zip(rows[r], rows[column])]
    out = [0.0] * n
    for r in range(n - 1, -1, -1):
        out[r] = (rows[r][n] - sum(rows[r][c] * out[c] for c in range(r + 1, n))) / rows[r][r]
    return out


def homography(points: list[dict[str, float]]) -> dict[str, Any]:
    """Przekształcenie obraz ``(u, v)`` → blat ``(x, y)`` metodą najmniejszych kwadratów, z błędem punktów w mm."""
    if len(points) < 4:
        raise DeviceError("Potrzebne są co najmniej 4 punkty kalibracji.")
    equations: list[tuple[list[float], float]] = []
    for p in points:
        u, v, x, y = p["u"], p["v"], p["x"] / 100, p["y"] / 100
        equations.append(([u, v, 1, 0, 0, 0, -u * x, -v * x], x))
        equations.append(([0, 0, 0, u, v, 1, -u * y, -v * y], y))
    normal = [[sum(row[i] * row[j] for row, _ in equations) for j in range(8)] for i in range(8)]
    right = [sum(row[i] * value for row, value in equations) for i in range(8)]
    h = _solve(normal, right)
    errors = []
    for p in points:
        x, y = apply(h, p["u"], p["v"])
        errors.append(round(math.dist((x, y), (p["x"], p["y"])), 1))
    return {"h": h, "errors": errors, "max_error": max(errors)}


def apply(h: list[float], u: float, v: float) -> tuple[float, float]:
    scale = h[6] * u + h[7] * v + 1
    if abs(scale) < 1e-9:
        raise DeviceError("Punkt leży na linii horyzontu kalibracji.")
    return 100 * (h[0] * u + h[1] * v + h[2]) / scale, 100 * (h[3] * u + h[4] * v + h[5]) / scale
