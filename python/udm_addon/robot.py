# SPDX-License-Identifier: Apache-2.0
"""Wykonanie operacji ramienia i kamery: wszystkie liczby (piksele, kąty) zostają tutaj, model ich nie liczy.

Urządzenie ramienia trzyma w polu ``arm`` kamerę, kalibrację i wysokości. Urządzenie kamery wskazuje ramię w
``arm_id``. Opisy sąsiednich urządzeń leżą obok w ``specs``, więc zmiana zgody albo kalibracji działa od razu.
"""

from __future__ import annotations

import base64
import math
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from udm_addon import acebott, arm, discovery, sim, store, vision
from udm_addon.arm import DeviceError

SETTINGS = {"block_h": 25.0, "grasp_z": 15.0, "safe_z": 80.0}
SETTING_LIMITS = {"block_h": (5.0, 80.0), "grasp_z": (3.0, 80.0), "safe_z": (20.0, 200.0), **acebott.SETTING_LIMITS}
#: o tyle w mm może się różnić położenie po przeniesieniu, żeby uznać je za udane
PLACED_WITHIN = 25.0


def driver_of(device: dict[str, Any]) -> str:
    """``acebott``: firmware producenta po HTTP (także symulator). ``xbpm``: nasz szkic."""
    if device["kind"] == "sim":
        return "acebott"
    return str((device.get("arm") or {}).get("driver") or "xbpm")


def settings_of(device: dict[str, Any]) -> dict[str, float]:
    vendor = acebott.SETTINGS if driver_of(device) == "acebott" else {}
    return {**SETTINGS, **vendor, **((device.get("arm") or {}).get("settings") or {})}


def work_dir(device: dict[str, Any]) -> Path:
    directory = device.get("_dir")
    if not directory:
        raise DeviceError("Brak katalogu urządzenia.")
    return Path(directory)


def sim_camera(device: dict[str, Any]) -> bool:
    camera = (device.get("arm") or {}).get("camera")
    return bool(camera.get("sim")) if camera else device["kind"] == "sim"


def camera_of(device: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """``(identyfikator, opis)`` kamery ramienia. Symulator ma własną."""
    if sim_camera(device):
        return "sim", None
    camera = (device.get("arm") or {}).get("camera")
    if not camera:
        raise DeviceError("Ramię nie ma kamery. Wybierz ją w UDM na stronie ramienia, sekcja Kamera i kalibracja.")
    return str(camera["id"]), camera


def calibration_of(device: dict[str, Any], camera_id: str) -> dict[str, Any] | None:
    found = (device.get("arm") or {}).get("calibration")
    return found if found and found.get("camera_id") == camera_id else None


NOT_CALIBRATED = (
    "Kamera nie jest skalibrowana. W UDM otwórz ramię, sekcja Kamera i kalibracja, i kliknij Kalibruj."
)


def _port(device: dict[str, Any]) -> int:
    default = 80 if driver_of(device) == "acebott" else arm.DEFAULT_PORT
    return (device.get("arm") or {}).get("port") or default


@contextmanager
def session(device: dict[str, Any], timeout: float = 45.0) -> Iterator[arm.Arm]:
    """Jedno połączenie z ramieniem na raz, także między procesami."""
    directory, ident = work_dir(device), device["id"]
    with arm.locked(directory / f"{ident}.lock", timeout):
        world = directory / f"{ident}.world.json"
        simulated = None
        if device["kind"] == "sim":
            simulated = sim.load_world(world)
            board = sim.Board(simulated, settings_of(device))
            link: Any = acebott.Link(board, directory / f"{ident}.pose.json", settings_of(device), sleep=lambda _: None)
        elif device["kind"] == "serial":
            from udm_addon.executors import port_of

            link = arm.SerialLink(port_of(device))
        elif driver_of(device) == "acebott":
            transport = acebott.Http(discovery.resolve_private(device["address"]), _port(device))
            link = acebott.Link(transport, directory / f"{ident}.pose.json", settings_of(device))
        else:
            link = arm.TcpLink(discovery.resolve_private(device["address"]), _port(device))
        try:
            yield arm.Arm(link, directory / f"{ident}.stop")
        finally:
            if simulated is not None:
                store.write_json(world, simulated.save())
            link.close()


def identify(device: dict[str, Any]) -> dict[str, Any] | None:
    """Jakie ramię jest po drugiej stronie: ``{driver, port}`` albo ``None``. Zajęty port to błąd."""
    if device["kind"] == "sim":
        return {"driver": "acebott", "port": None}
    if device["kind"] == "serial":
        from udm_addon.executors import port_of

        return {"driver": "xbpm", "port": None} if _says_xbpm(arm.SerialLink(port_of(device))) else None
    if device["kind"] != "network":
        return None
    address = discovery.resolve_private(device["address"])
    known = (device.get("arm") or {}).get("port")
    line_port = known if known and driver_of(device) == "xbpm" else arm.DEFAULT_PORT
    if discovery.port_open(address, line_port) and _says_xbpm(arm.TcpLink(address, line_port)):
        return {"driver": "xbpm", "port": line_port}
    listed = (device.get("info") or {}).get("ports") or []
    for port in dict.fromkeys([*([known] if known else []), *(p for p in listed if p in acebott.PORTS)]):
        if acebott.looks_like(acebott.Http(address, port)):
            return {"driver": "acebott", "port": port}
    return None


def _says_xbpm(link: Any) -> bool:
    try:
        for _ in range(3):
            try:
                reply = link.request("id", 1.0)
            except DeviceError:
                continue
            return reply.startswith("ok id=xbpm-arm")
        return False
    finally:
        link.close()


def snapshot(device: dict[str, Any]) -> vision.Frame:
    """Klatka z kamery ramienia."""
    camera_id, camera = camera_of(device)
    if camera_id == "sim":
        with session(device) as robot:
            if hasattr(robot.link, "frame"):
                return vision.Frame(sim.WIDTH, sim.HEIGHT, robot.link.frame())
            reply = arm.parse_fields(robot.ask("frame"))
        pixels = zlib.decompress(base64.b64decode(reply["data"]))
        return vision.Frame(int(reply["w"]), int(reply["h"]), pixels)
    assert camera is not None
    with arm.locked(work_dir(device) / f"{camera_id}.camera.lock", 30):
        return vision.capture(camera)


def image(frame: vision.Frame) -> dict[str, Any]:
    return {
        "width": frame.width,
        "height": frame.height,
        "_image": ["image/png", base64.b64encode(frame.png()).decode("ascii")],
    }


def detect(device: dict[str, Any], frame: vision.Frame, colour: str | None) -> list[dict[str, Any]]:
    """Obiekty z położeniem na blacie w mm, gdy jest kalibracja, inaczej w ułamkach obrazu."""
    camera_id, _ = camera_of(device)
    calibration = calibration_of(device, camera_id)
    out = []
    for blob in vision.find_blobs(frame, colour):
        item: dict[str, Any] = {"color": blob["color"]}
        if calibration:
            h = calibration["h"]
            x, y = vision.apply(h, blob["u"], blob["v"])
            half = blob["width"] / 2
            size = math.dist(vision.apply(h, blob["u"] - half, blob["v"]), vision.apply(h, blob["u"] + half, blob["v"]))
            item |= {"x": round(x), "y": round(y), "size_mm": round(size)}
        else:
            item |= {"image_u": round(blob["u"], 3), "image_v": round(blob["v"], 3)}
        out.append(item)
    return out


def with_reach(robot: arm.Arm, device: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    values = settings_of(device)
    heights = (values["grasp_z"], values["safe_z"])
    for item in items:
        if "x" in item:
            item["reachable"] = arm.reachable(robot.geometry, item["x"], item["y"], heights)
    return items


def find_one(device: dict[str, Any], colour: str) -> dict[str, Any]:
    if not calibration_of(device, camera_of(device)[0]):
        raise DeviceError(NOT_CALIBRATED)
    found = detect(device, snapshot(device), colour)
    if not found:
        raise DeviceError(
            f"Kamera nie widzi obiektu w kolorze {colour}. Sprawdź światło, czy ramię go nie zasłania i czy leży "
            "w kadrze."
        )
    return found[0]


def plan_pick(robot: arm.Arm, device: dict[str, Any], x: float, y: float) -> list[dict[str, Any]]:
    values = settings_of(device)
    return arm.pick_steps(robot.geometry, robot.state()["angles"], x, y, values["grasp_z"], values["safe_z"])


def plan_place(
    robot: arm.Arm, device: dict[str, Any], x: float, y: float, angles: tuple[float, float, float] | None = None
) -> list[dict[str, Any]]:
    values = settings_of(device)
    start = angles or robot.state()["angles"]
    return arm.place_steps(robot.geometry, start, x, y, values["grasp_z"], values["safe_z"])


def describe(robot: arm.Arm) -> dict[str, Any]:
    state = robot.state()
    x, y, z = arm.forward(robot.geometry, *state["angles"])
    out = {
        "x": round(x), "y": round(y), "z": round(z), "gripper_open_percent": round(state["grip"]),
        "angles": dict(zip(arm.JOINTS, state["angles"])), "moving": state["moving"],
    }
    if not state["known"]:
        out["note"] = "Położenie jeszcze nieznane. Pierwszy ruch (np. home) ustawi ramię płynnie."
    return out


def stop(device: dict[str, Any]) -> dict[str, Any]:
    """Działa też w czasie ruchu prowadzonego przez inny proces: on widzi znacznik i sam wysyła stop."""
    arm.request_stop(work_dir(device) / f"{device['id']}.stop")
    try:
        with session(device, timeout=0.5) as robot:
            robot.stop()
    except DeviceError as exc:
        if "zajęte" not in str(exc):
            raise
    return {"stopped": True}


def target_of(device: dict[str, Any]) -> dict[str, Any]:
    """Urządzenie ramienia dla operacji. Kamera działa przez przypięte ramię."""
    if device.get("arm") is not None or device["kind"] == "sim":
        return device
    if device.get("arm_id"):
        found = store.read_json(work_dir(device) / f"{device['arm_id']}.json", None)
        if found:
            return {**found, "_dir": str(work_dir(device))}
    if device["kind"] in ("serial", "network"):
        return {**device, "arm": {}}
    raise DeviceError("Kamera nie ma przypiętego ramienia. Wybierz ją w UDM na stronie ramienia.")


def _camera_only(device: dict[str, Any], op_type: str, args: dict[str, Any]) -> Any:
    """Zdjęcie i szukanie na kamerze, do której nie przypięto ramienia: bez milimetrów."""
    camera = {**device, "config": {}}
    with arm.locked(work_dir(device) / f"{device['id']}.camera.lock", 30):
        frame = vision.capture(camera)
    if op_type == "camera.photo":
        return image(frame)
    found = [
        {"color": b["color"], "image_u": round(b["u"], 3), "image_v": round(b["v"], 3)}
        for b in vision.find_blobs(frame, args.get("color"))
    ]
    return {"objects": found, "note": "Bez ramienia i kalibracji położenie to tylko ułamek obrazu."}


def execute(device: dict[str, Any], op: dict[str, Any], args: dict[str, Any]) -> Any:
    kind = op["type"]
    if device["kind"] in ("usb", "network") and device.get("arm") is None and not device.get("arm_id") \
            and kind.startswith("camera."):
        return _camera_only(device, kind, args)
    target = target_of(device)
    if op["permission"] != "read" and kind != "arm.stop" and not target.get("allow_writes"):
        raise DeviceError(
            "Operacja porusza ramieniem, a zapis jest wyłączony. Administrator włącza go w UDM na stronie "
            "urządzenia ramienia."
        )
    if target is not device and device["kind"] in ("usb", "network") and camera_of(target)[0] != device["id"]:
        raise DeviceError("Ramię ma teraz wybraną inną kamerę.")
    if kind == "arm.stop":
        return stop(target)
    if kind == "camera.photo":
        return image(snapshot(target))
    if kind == "camera.find":
        frame = snapshot(target)
        found = detect(target, frame, args.get("color"))
        if found and "x" in found[0]:
            with session(target) as robot:
                found = with_reach(robot, target, found)
            return {"objects": found, "units": "mm od osi podstawy: x do przodu, y w lewo"}
        return {"objects": found, **({"note": NOT_CALIBRATED} if found else {})}
    if kind == "arm.move_object":
        return move_object(target, args["color"], args["x"], args["y"])
    if kind == "arm.pick_object":
        with session(target) as robot:
            robot.park()
        found = find_one(target, args["color"])
        with session(target) as robot:
            robot.run(plan_pick(robot, target, found["x"], found["y"]))
            return {"picked_at": {"x": found["x"], "y": found["y"]}, "arm": describe(robot),
                    "note": "Ramię nie czuje, czy trzyma klocek. Po odłożeniu sprawdź kamerą."}
    with session(target) as robot:
        if kind == "arm.home":
            robot.home()
        elif kind == "arm.park":
            robot.park()
        elif kind == "arm.gripper":
            robot.run([{"do": "grip", "value": 100 if args["action"] == "open" else 0}])
        elif kind == "arm.pick":
            robot.run(plan_pick(robot, target, args["x"], args["y"]))
        elif kind == "arm.place":
            robot.run(plan_place(robot, target, args["x"], args["y"]))
        elif kind == "arm.move_to":
            values = settings_of(target)
            goal = (args["x"], args["y"], args["z"])
            robot.run(arm.goto(robot.geometry, robot.state()["angles"], goal, values["safe_z"]))
        return describe(robot)


def move_object(device: dict[str, Any], colour: str, x: float, y: float) -> dict[str, Any]:
    with session(device) as robot:
        values = settings_of(device)
        if not arm.reachable(robot.geometry, x, y, (values["grasp_z"], values["safe_z"])):
            raise arm.Unreachable(f"Cel x={x:.0f} y={y:.0f} mm jest poza zasięgiem ramienia.")
        robot.park()
    found = find_one(device, colour)
    with session(device) as robot:
        picking = plan_pick(robot, device, found["x"], found["y"])
        # oba etapy zaplanowane przed pierwszym ruchem
        placing = plan_place(robot, device, x, y, arm.end_of(picking, robot.state()["angles"]))
        robot.run(picking + placing)
        robot.park()
    frame = snapshot(device)
    seen = detect(device, frame, colour)
    out: dict[str, Any] = {"from": {"x": found["x"], "y": found["y"]}, "to": {"x": round(x), "y": round(y)}}
    if not seen:
        return out | {"verified": False, "note": "Po przeniesieniu kamera nie widzi klocka."}
    best = min(seen, key=lambda o: math.dist((o["x"], o["y"]), (x, y)))
    off = math.dist((best["x"], best["y"]), (x, y))
    return out | {"seen_at": {"x": best["x"], "y": best["y"]}, "off_mm": round(off), "verified": off <= PLACED_WITHIN}


# ---------------------------------------------------------------- kalibracja


def calibration_points(device: dict[str, Any]) -> list[dict[str, float]]:
    """Sześć punktów rozłożonych w zasięgu, na wysokości wierzchu klocka."""
    with session(device) as robot:
        g = robot.geometry
    values = settings_of(device)
    heights = (values["block_h"], values["safe_z"])
    angles = [max(g.base[0], -45.0), 0.0, min(g.base[1], 45.0)]
    band = [r for r in range(20, 400, 2) if arm.reachable(g, r, 0, heights)]
    if len(band) < 5:
        raise DeviceError("Przy tych wysokościach ramię prawie nigdzie nie sięga. Popraw wysokości albo config.h.")
    near, far = band[0] + 0.12 * (band[-1] - band[0]), band[0] + 0.85 * (band[-1] - band[0])
    return [
        {"x": round(r * math.cos(math.radians(a))), "y": round(r * math.sin(math.radians(a)))}
        for r in (near, far)
        for a in angles
    ]


def show_point(device: dict[str, Any], x: float, y: float) -> None:
    """Chwytak (zamknięty) w punkcie kalibracji, żeby dało się go kliknąć na zdjęciu."""
    if not device.get("allow_writes"):
        raise DeviceError("Kalibracja porusza ramieniem. Najpierw włącz zezwolenie na zapis do urządzenia.")
    values = settings_of(device)
    with session(device) as robot:
        target = (x, y, values["block_h"])
        steps = arm.goto(robot.geometry, robot.state()["angles"], target, values["safe_z"])
        robot.run([{"do": "grip", "value": 0}, *steps])


def calibrate(device: dict[str, Any], points: list[dict[str, float]]) -> dict[str, Any]:
    camera_id, _ = camera_of(device)
    result = vision.homography(points)
    return {"camera_id": camera_id, "h": result["h"], "errors": result["errors"], "max_error": result["max_error"],
            "points": points}
