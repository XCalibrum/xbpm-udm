# SPDX-License-Identifier: Apache-2.0
"""Ramię ACEBOTT QD022 z firmware producenta (przykłady APP albo Web): nic nie trzeba wgrywać.

``Link`` przyjmuje te same komendy co nasze ramię (``arm.Arm``), a sam mówi po HTTP producenta:
``GET /control?var=car&val=N&s1=..&s2=..&s3=..&s4=..``. Fakty o firmware, na których to stoi:

* ``val`` 25, 26, 27 i 28 zapisują od razu kąt podstawy (``s1``), barku (``s2``), łokcia (``s3``) i chwytaka
  (``s4``), a 21, 22 i 23 dojeżdżają płynnie przez około sekundę. 3 to bezczynność.
* Każde żądanie nadpisuje wszystkie cztery wartości, a brakująca staje się zerem. ``s4`` czytane jest tylko,
  gdy w żądaniu nie ma ``s1``, ``s2`` ani ``s3``.
* Płytka nie podaje pozycji (``val=100`` pokazuje tylko ostatni ruch punktowy), więc pozycję pamiętamy sami.
* Firmware pomija ruch barku i łokcia, który według jego wzoru zszedłby pod blat.

Płytka obsługuje jedną wartość naraz w pętli, dlatego ruch płynny robimy tutaj: małe kroki, jeden staw na żądanie.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any

from udm_addon import arm

#: porty, pod którymi szukamy płytki (80 = firmware producenta, 8080 = nasz symulator)
PORTS = (80, 8080)
#: wartości z przykładów producenta. Długości można poprawić w UDM po złożeniu ramienia
SETTINGS = {"base_h": 80.0, "upper": 70.0, "fore": 120.0, "base_center": 98.0, "claw_open": 170.0, "claw_closed": 100.0}
SETTING_LIMITS = {
    "base_h": (40.0, 200.0), "upper": (30.0, 200.0), "fore": (50.0, 250.0),
    "base_center": (60.0, 120.0), "claw_open": (90.0, 180.0), "claw_closed": (90.0, 180.0),
}
#: ostrożne zakresy serw barku i łokcia (firmware sam dopuszcza 0 do 180)
SHOULDER_SERVO = (20, 160)
ELBOW_SERVO = (10, 170)
#: największy skok serwa w jednym żądaniu i odstęp między żądaniami
STEP = 3.0
PACE = 0.04
#: tyle trwa płynny dojazd (30 kroków po 30 ms) i ruch chwytaka
RAMP = 1.0
GRIP_WAIT = 1.1


def geometry(settings: dict[str, float]) -> arm.Geometry:
    """Model producenta: serwa szeregowo, długość przedramienia do końca chwytaka."""
    center = settings["base_center"]
    return arm.Geometry(
        linkage=False, base_h=settings["base_h"], shoulder_r=0.0, upper=settings["upper"], fore=settings["fore"],
        tool=0.0, tool_z=0.0, base=(-center, 180 - center),
        shoulder=(180 - SHOULDER_SERVO[1], 180 - SHOULDER_SERVO[0]),
        elbow=(ELBOW_SERVO[0] - 180, ELBOW_SERVO[1] - 180), speed=60.0, home=(0.0, 90.0, -90.0),
    )


def servo_of(settings: dict[str, float], base: float, shoulder: float, elbow: float) -> list[int]:
    return [round(settings["base_center"] + base), round(180 - shoulder), round(180 + elbow)]


def allowed(shoulder_servo: float, elbow_servo: float) -> bool:
    """Ten sam warunek co ``limitZ`` w firmware producenta: inaczej płytka po cichu pominęłaby ruch."""
    a = math.radians(shoulder_servo)
    return 7 * math.sin(a) + 12 * math.sin(a + math.radians(180 - elbow_servo)) + 10 > 0.3


class Http:
    def __init__(self, host: str, port: int) -> None:
        self.host, self.port = host, port

    def get(self, path: str, timeout: float = 4.0) -> bytes:
        conn = HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            data = response.read(4_000_000)
        except (OSError, HTTPException) as exc:
            raise arm.DeviceError(
                f"Ramię pod adresem {self.host}:{self.port} nie odpowiada ({exc}). Sprawdź, czy jest włączone "
                "i czy serwer XBPM jest w tej samej sieci."
            ) from exc
        finally:
            conn.close()
        if response.status != 200:
            raise arm.DeviceError(f"Ramię odpowiedziało kodem HTTP {response.status}.")
        return data


def looks_like(transport: Any) -> bool:
    """``val=100`` zwraca trzy liczby po przecinku i niczego nie rusza."""
    try:
        reply = transport.get("/control?var=car&val=100", 2.0).decode("ascii", errors="replace").strip()
    except arm.DeviceError:
        return False
    parts = reply.split(",")
    return len(parts) == 3 and all(p.strip().lstrip("-").isdigit() for p in parts)


class Link:
    """Komendy naszego protokołu tłumaczone na żądania HTTP producenta."""

    def __init__(
        self, transport: Any, state_path: Path, settings: dict[str, float] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.transport = transport
        self.path = state_path
        self.settings = {**SETTINGS, **{k: v for k, v in (settings or {}).items() if k in SETTINGS}}
        self.geometry = geometry(self.settings)
        self.sleep = sleep
        #: czy ktoś poprosił o zatrzymanie (ustawia ``arm.Arm``)
        self.should_stop: Callable[[], bool] = lambda: False
        #: w tym połączeniu płytka dostała już naszą pozycję płynnym ruchem
        self.synced = False
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))["pose"]
            self.pose = [float(v) for v in saved][:4]
            self.known = len(self.pose) == 4
        except (OSError, ValueError, KeyError, TypeError):
            self.known = False
        if not self.known:
            self.pose = [*self.geometry.home, 100.0]
        self.servo = servo_of(self.settings, *self.pose[:3])

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"pose": self.pose}), encoding="utf-8")

    def _send(self, val: int, **values: int) -> None:
        query = "".join(f"&{name}={value}" for name, value in values.items())
        self.transport.get(f"/control?var=car&val={val}{query}")

    def _joints(self) -> dict[str, int]:
        return {"s1": self.servo[0], "s2": self.servo[1], "s3": self.servo[2]}

    def _idle(self) -> None:
        self._send(3, **self._joints())

    def _write(self, joint: int, value: int) -> None:
        """Jeden staw. Żądanie niesie wszystkie trzy kąty, żeby pętla płytki nie przeczytała zera."""
        self.servo[joint] = value
        self._send(25 + joint, **self._joints())
        self.sleep(PACE)

    def _sync(self) -> None:
        """Płytka mogła się zrestartować albo ktoś ruszał joystickiem: najpierw płynny dojazd do naszej pozycji,
        żeby kolejne natychmiastowe kroki nie były skokiem."""
        if self.synced:
            return
        for joint in (1, 2, 0):
            self._send(21 + joint, **self._joints())
            self.sleep(RAMP)
        for joint in (1, 2, 0):
            self._write(joint, self.servo[joint])
        self._idle()
        self.synced = self.known = True
        self._save()

    def _move(self, target: list[float]) -> None:
        goal = servo_of(self.settings, *target)
        self._sync()
        start = list(self.servo)
        count = max(1, math.ceil(max(abs(a - b) for a, b in zip(start, goal)) / STEP))
        pose = list(self.pose[:3])
        try:
            for i in range(1, count + 1):
                if self.should_stop():
                    raise arm.DeviceError("Ruch zatrzymano.")
                point = [round(a + (b - a) * i / count) for a, b in zip(start, goal)]
                changed = [j for j in range(3) if point[j] != self.servo[j]]
                # bark i łokieć w takiej kolejności, której firmware nie odrzuci
                if 1 in changed and 2 in changed and not allowed(point[1], self.servo[2]):
                    changed.sort(key=lambda j: (j == 1, j))
                for joint in changed:
                    pair = [point[1] if joint == 1 else self.servo[1], point[2] if joint == 2 else self.servo[2]]
                    if joint and not allowed(*pair):
                        raise arm.Unreachable("Firmware ramienia uznałby ten ruch za zejście pod blat.")
                    self._write(joint, point[joint])
            # ostatnia wartość jeszcze raz: wcześniejsze żądanie mogło zostać nadpisane, zanim płytka je przeczytała
            for joint in range(3):
                self._write(joint, goal[joint])
            pose = list(target)
        finally:
            center = self.settings["base_center"]
            if pose == list(self.pose[:3]):
                pose = [self.servo[0] - center, 180 - self.servo[1], self.servo[2] - 180]
            self.pose[:3] = pose
            self._save()
            self._idle()

    def _grip(self, percent: float) -> None:
        closed, opened = self.settings["claw_closed"], self.settings["claw_open"]
        angle = round(closed + (opened - closed) * percent / 100)
        # s4 płytka czyta tylko bez s1..s3, więc najpierw bezczynność, żeby żaden staw nie dostał zera
        self._idle()
        self.sleep(PACE)
        self._send(28, s4=angle)
        self.sleep(GRIP_WAIT)
        self._send(3, s4=angle)
        self.pose[3] = percent
        self._save()

    def request(self, command: str, timeout: float = 2.0) -> str:
        words = command.split()
        word = words[0]
        if word == "id":
            if not looks_like(self.transport):
                raise arm.DeviceError("Pod tym adresem nie ma ramienia z firmware producenta (brak odpowiedzi na /control).")
            return "ok id=xbpm-arm driver=acebott"
        if word == "config":
            return self.geometry.config_line()
        if word == "state":
            p = self.pose
            return f"ok base={p[0]:.1f} shoulder={p[1]:.1f} elbow={p[2]:.1f} grip={p[3]:.0f} moving=0 known={int(self.known)}"
        if word == "stop":
            self._idle()
            return "ok"
        if word == "home":
            self._move(list(self.geometry.home))
            return "ok t=0"
        if word == "grip":
            self._grip(float(words[1]))
            return "ok t=0"
        if word == "move":
            values = dict(part.split("=", 1) for part in words[1:])
            target = [float(values.get(name, self.pose[i])) for i, name in enumerate(arm.JOINTS)]
            self._move(target)
            return "ok t=0"
        return "err unknown"

    def frame(self) -> bytes:
        """Tylko symulator: płytka producenta nie ma kamery."""
        return self.transport.get("/frame", 10.0)

    def close(self) -> None:
        pass
