# SPDX-License-Identifier: Apache-2.0
"""Gotowe zestawy operacji dla ramienia i kamery. Bez AI: typy, parametry i poziom są stałe w kodzie.

Zapisana operacja może mieć własny tytuł i opis, ale parametrów ani poziomu nie da się nią obniżyć.
"""

from __future__ import annotations

from typing import Any

COLOURS = ["red", "green", "blue", "yellow"]
#: porty urządzeń, na których mogą działać typy z tego modułu
ARM_KINDS = ("serial", "network", "sim")
CAMERA_KINDS = ("usb", "network")


def _number(name: str, description: str, low: float, high: float) -> dict[str, Any]:
    return {"name": name, "type": "number", "description": description, "required": True, "minimum": low, "maximum": high}


def _colour(required: bool) -> dict[str, Any]:
    return {
        "name": "color", "type": "string", "required": required, "enum": COLOURS, "max_length": 10,
        "description": "red = czerwony, green = zielony, blue = niebieski, yellow = żółty",
    }


_X = _number("x", "mm do przodu od osi podstawy ramienia", -300, 300)
_Y = _number("y", "mm w lewo od osi podstawy ramienia, w prawo ujemne", -300, 300)

#: typ → (poziom, parametry, nazwa operacji, (tytuł, opis) po polsku, (tytuł, opis) po angielsku)
_DEFINITIONS: list[tuple[str, str, list[dict[str, Any]], str, tuple[str, str], tuple[str, str]]] = [
    ("arm.state", "read", [], "arm_state",
     ("Stan ramienia", "Kąty stawów, położenie chwytaka w mm od podstawy i rozwarcie chwytaka."),
     ("Arm state", "Joint angles, gripper position in mm from the base and gripper opening.")),
    ("camera.photo", "read", [], "take_photo",
     ("Zdjęcie blatu", "Jedna klatka z kamery jako obraz. Zdjęcie trafia do modelu AI, który o nie prosi."),
     ("Take a photo", "One camera frame as an image. The picture goes to the AI model that asks for it.")),
    ("camera.find", "read", [_colour(False)], "find_objects",
     ("Znajdź klocki", "Kolorowe obiekty widziane przez kamerę i ich położenie na blacie w mm (po kalibracji)."),
     ("Find blocks", "Coloured objects seen by the camera and their table position in mm (once calibrated).")),
    ("arm.move_object", "control", [_colour(True), _X, _Y], "move_object",
     ("Przenieś klocek", "Sam znajduje kamerą klocek w podanym kolorze, przenosi go na (x, y) i sprawdza kamerą wynik."),
     ("Move a block", "Finds the block of the colour with the camera, moves it to (x, y) and checks the result.")),
    ("arm.pick_object", "control", [_colour(True)], "pick_object",
     ("Podnieś klocek", "Znajduje kamerą klocek w podanym kolorze i go podnosi."),
     ("Pick up a block", "Finds the block of the colour with the camera and picks it up.")),
    ("arm.pick", "control", [_X, _Y], "pick_at",
     ("Chwyć w punkcie", "Podjeżdża nad (x, y), zjeżdża, zamyka chwytak i unosi."),
     ("Pick at position", "Moves above (x, y), goes down, closes the gripper and lifts.")),
    ("arm.place", "control", [_X, _Y], "place_at",
     ("Odłóż w punkcie", "Przenosi trzymany przedmiot na (x, y), zjeżdża, otwiera chwytak i unosi."),
     ("Place at position", "Carries the held object to (x, y), goes down, opens the gripper and lifts.")),
    ("arm.move_to", "control", [_X, _Y, _number("z", "wysokość nad blatem w mm", 3, 300)], "move_to",
     ("Przesuń chwytak", "Przesuwa chwytak w punkt (x, y, z) nad blatem, przez bezpieczną wysokość."),
     ("Move the gripper", "Moves the gripper to (x, y, z) above the table, via the safe height.")),
    ("arm.gripper", "control",
     [{"name": "action", "type": "string", "required": True, "enum": ["open", "close"], "max_length": 5,
       "description": "open otwiera, close zamyka"}], "gripper",
     ("Chwytak", "Otwiera albo zamyka chwytak."),
     ("Gripper", "Opens or closes the gripper.")),
    ("arm.home", "control", [], "home",
     ("Pozycja spoczynkowa", "Wraca do pozycji spoczynkowej."),
     ("Home position", "Returns to the home pose.")),
    ("arm.park", "control", [], "park",
     ("Odsuń z widoku kamery", "Odsuwa ramię w bok, żeby kamera widziała blat."),
     ("Out of the camera view", "Moves the arm aside so the camera sees the table.")),
    ("arm.stop", "control", [], "stop",
     ("Zatrzymaj", "Natychmiast przerywa ruch ramienia. Działa także przy wyłączonym zapisie."),
     ("Stop", "Stops the arm at once. Works even when writing is disabled.")),
]

TYPES: dict[str, tuple[str, list[dict[str, Any]]]] = {d[0]: (d[1], d[2]) for d in _DEFINITIONS}
#: typy, które urządzenie kamery wykonuje przez przypięte do niej ramię
THROUGH_CAMERA = (
    "camera.photo", "camera.find", "arm.state", "arm.move_object", "arm.pick_object", "arm.pick", "arm.place",
    "arm.home", "arm.park", "arm.stop",
)


def allowed_for(kind: str) -> tuple[str, ...]:
    out: list[str] = []
    if kind in ARM_KINDS:
        out += TYPES
    if kind in CAMERA_KINDS:
        out += [t for t in THROUGH_CAMERA if t not in out]
    return tuple(out)


def operations_for(types: tuple[str, ...] | list[str], lang: str = "pl") -> list[dict[str, Any]]:
    """Gotowe operacje w postaci, którą przyjmuje ``operations.validate``."""
    out = []
    for kind, permission, params, name, pl, en in _DEFINITIONS:
        if kind in types:
            title, description = en if lang == "en" else pl
            out.append({
                "name": name, "title": title, "description": description, "permission": permission,
                "type": kind, "params": [dict(p) for p in params], "config": {},
            })
    return out
