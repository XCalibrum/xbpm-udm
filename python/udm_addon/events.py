# SPDX-License-Identifier: Apache-2.0
"""Wyzwalacze: skąd urządzenie daje komunikaty, jak je odczytać i które z nich uruchamiają zdarzenie w XBPM.

Tak jak operacje, wyzwalacz to dane, nie kod. Wzór wiersza (``T:{temp} H:{hum}``) czyta się prostym szukaniem
tekstu, bez wyrażeń regularnych, więc zły wzór nie zatrzyma serwera.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import deque
from datetime import datetime
from typing import Any

from udm_addon import helpers, operations
from udm_addon.operations import Invalid

MAX_TRIGGERS = 20
MAX_TEXT = 4000
#: tyle zdarzeń na minutę może dać jeden wyzwalacz, reszta przepada (ochrona przed zalaniem procesami)
MAX_PER_MINUTE = 60
OPERATORS = ("eq", "ne", "gt", "ge", "lt", "le", "contains", "exists")
FIELD = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]{0,40})\}")
PATH = re.compile(r"^[^\s.][^.]{0,60}(\.[^.]{1,60}){0,5}$")
MOUSE_EVENTS = ("press", "release", "wheel")
KEYBOARD_SOURCES = ("input.key", "input.scan")
CAMERA_CLASSES = ("Camera", "Image")
POLLED = (
    "http.request", "tcp.exchange", "serial.exchange", "ipp.status", "ipp.jobs", "printer.status", "printer.jobs",
)

#: źródło → opis dla AI i pola formularza (nazwa, typ, wartość domyślna)
SOURCES: dict[str, tuple[str, list[dict[str, Any]]]] = {
    "serial.lines": (
        "Wiersze, które urządzenie samo wysyła na port szeregowy. config: {baud}. Komunikat: {text}",
        [{"name": "baud", "type": "choice", "options": list(operations.BAUDS), "default": 9600}],
    ),
    "tcp.lines": (
        "Wiersze wysyłane przez urządzenie po połączeniu z portem TCP. config: {port}. Komunikat: {text}",
        [{"name": "port", "type": "integer", "default": 9100}],
    ),
    "input.button": (
        "Przyciski i kółko myszy. config: {events: lista z press, release, wheel}. "
        "Komunikat: {button: left|right|middle|back|forward|wheel, action: press|release|wheel, direction: up|down}",
        [{"name": "events", "type": "multi", "options": list(MOUSE_EVENTS), "default": ["press"]}],
    ),
    "input.scan": ("Kod z czytnika działającego jak klawiatura. config: {}. Komunikat: {code}", []),
    "input.key": ("Pojedynczy klawisz (pilot, przycisk nożny). config: {}. Komunikat: {key, code}", []),
    "camera.motion": (
        "Ruch w obrazie kamery. config: {area: procent obrazu, który musi się zmienić, 0.5 do 80}, dla kamery "
        "sieciowej także {scheme: rtsp|http, port, path}. Komunikat: {motion: procent zmienionego obrazu}",
        [{"name": "area", "type": "number", "default": 2}],
    ),
    "poll.change": (
        "Co interval_s sekund odczytuje stan i zgłasza jego zmianę. config: {interval_s: 5 do 86400, watch: "
        "opcjonalna ścieżka pola, którego zmiana się liczy, request: {type, config}} z typem operacji odczytu bez "
        "parametrów. Komunikat: pola odpowiedzi oraz changed (lista zmienionych pól) i previous (poprzedni stan)",
        [
            {"name": "interval_s", "type": "integer", "default": 30},
            {"name": "watch", "type": "text", "default": ""},
        ],
    ),
    "device.presence": (
        "Podłączenie i odłączenie urządzenia. config: {interval_s: co ile sekund sprawdzać, 2 do 86400}. "
        "Komunikat: {state: connected|disconnected}",
        [{"name": "interval_s", "type": "integer", "default": 15}],
    ),
}
_NETWORK_CAMERA = [
    {"name": "scheme", "type": "choice", "options": ["rtsp", "http"], "default": "rtsp"},
    {"name": "port", "type": "integer", "default": 554},
    {"name": "path", "type": "text", "default": "/"},
]


def sources_for(device: dict[str, Any]) -> list[str]:
    info = device.get("info") or {}
    kind = device["kind"]
    if kind == "sim":
        return []
    if kind == "serial":
        own = ["serial.lines", "poll.change"]
    elif kind == "network":
        own = ["poll.change", "tcp.lines", "camera.motion"]
    elif kind == "printer":
        own = ["poll.change"]
    elif kind == "input":
        own = ["input.button"] if info.get("input") == "mouse" else ["input.scan", "input.key"]
    elif kind == "usb" and info.get("device_class") in CAMERA_CLASSES:
        own = ["camera.motion"]
    else:
        own = []
    return [*own, "device.presence"]


def presence_interval(device: dict[str, Any]) -> int:
    return 3 if device["kind"] in ("serial", "input") else 15


def reads(device: dict[str, Any]) -> list[dict[str, Any]]:
    """Odczyty, których zmianę można śledzić: wbudowane, zapisane operacje i znalezione przez AI."""
    if "poll.change" not in sources_for(device):
        return []
    built = []
    if device["kind"] == "printer":
        built = [{"name": n, "type": n, "config": {}} for n in ("printer.status", "printer.jobs")]
    elif device["kind"] == "network" and 631 in ((device.get("info") or {}).get("ports") or []):
        built = [{"name": "ipp_status", "type": "ipp.status", "config": {"port": 631, "path": "/ipp/print"}}]
    saved = [
        o for o in device.get("operations") or []
        if o["type"] in POLLED and o["permission"] == "read" and not o["params"]
    ]
    out: dict[str, dict[str, Any]] = {}
    # zapisane i znalezione mają czytelniejsze nazwy, więc zastępują wbudowane o tym samym odczycie
    for op in [*built, *(device.get("events") or []), *saved]:
        out[request_id(op)] = op
    return list(out.values())


def request_id(op: dict[str, Any]) -> str:
    data = json.dumps([op["type"], op["config"]], sort_keys=True, ensure_ascii=False)
    return "poll:" + hashlib.sha256(data.encode("utf-8")).hexdigest()[:12]


def command_of(op: dict[str, Any]) -> str:
    """Dokładnie to, co będzie wysyłane do urządzenia przy każdym sprawdzeniu."""
    config = op["config"]
    sent = config.get("send") or (f"{config.get('method', 'IPP')} {config['path']}" if "path" in config else "")
    extra = " ".join(json.dumps(config[k], ensure_ascii=False) for k in ("query", "body") if k in config)
    return " ".join(p for p in (op["type"], str(sent), extra) if p)


def listenable(device: dict[str, Any]) -> list[dict[str, Any]]:
    """Na co można nasłuchiwać: każda pozycja to gotowe źródło i pola do ustawienia."""
    out = []
    for name in sources_for(device):
        if name == "poll.change":
            continue
        fields = list(SOURCES[name][1])
        if name == "camera.motion" and device["kind"] == "network":
            fields += _NETWORK_CAMERA
        if name == "device.presence":
            fields = [{**fields[0], "default": presence_interval(device)}]
        out.append({
            "id": name, "title": None, "command": "", "source": {"type": name, "config": {}},
            "fields": fields, "missing": helpers.missing(name),
        })
    polled = [
        {
            "id": request_id(op),
            "title": op.get("title"),
            "command": command_of(op),
            "source": {"type": "poll.change", "config": {"request": {"type": op["type"], "config": op["config"]}}},
            "fields": list(SOURCES["poll.change"][1]),
            "missing": [],
        }
        for op in reads(device)
    ]
    return [*polled, *out]


def preset_id(trigger: dict[str, Any]) -> str:
    data = json.dumps([trigger[k] for k in ("event_name", "source", "template", "conditions")], sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:12]


def presets(device: dict[str, Any]) -> list[dict[str, Any]]:
    """Przyjęte propozycje, które nadal mają z czego czytać (odczyt usuniętej operacji znika z listy)."""
    known = {request_id(o) for o in reads(device)}
    out = []
    for trigger in device.get("presets") or []:
        request = trigger["source"]["config"].get("request")
        if not request or request_id(request) in known:
            out.append({"id": preset_id(trigger), "trigger": trigger})
    return out


def _number(value: Any, low: float, high: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise Invalid(f"{what}: liczba od {low:g} do {high:g}.")
    return value


def source(raw: Any, device: dict[str, Any]) -> dict[str, Any]:
    """Sprawdzone źródło ``{type, config}``."""
    if not isinstance(raw, dict):
        raise Invalid("Brak źródła zdarzeń.")
    kind, given = str(raw.get("type", "")), raw.get("config") or {}
    if kind not in sources_for(device):
        raise Invalid(f"Źródło „{kind}” nie działa dla tego urządzenia.")
    if not isinstance(given, dict):
        raise Invalid("config źródła musi być obiektem.")
    config: dict[str, Any] = {}
    if kind == "serial.lines":
        config["baud"] = given.get("baud", 9600)
        if config["baud"] not in operations.BAUDS:
            raise Invalid("Nieobsługiwana prędkość portu (baud).")
    elif kind == "tcp.lines":
        config["port"] = int(_number(given.get("port"), 1, 65535, "port"))
    elif kind == "input.button":
        events = given.get("events") or ["press"]
        if not isinstance(events, list) or any(e not in MOUSE_EVENTS for e in events):
            raise Invalid("events: lista z press, release, wheel.")
        config["events"] = [e for e in MOUSE_EVENTS if e in events]
    elif kind == "camera.motion":
        config["area"] = _number(given.get("area", 2), 0.5, 80, "area")
        if device["kind"] == "network":
            config["scheme"] = given.get("scheme", "rtsp")
            if config["scheme"] not in ("rtsp", "http"):
                raise Invalid("scheme: rtsp albo http.")
            config["port"] = int(_number(given.get("port", 554), 1, 65535, "port"))
            config["path"] = operations.clean_path(given.get("path", "/"))
    elif kind == "device.presence":
        interval = given.get("interval_s", presence_interval(device))
        config["interval_s"] = int(_number(interval, 2, 86400, "interval_s"))
    elif kind == "poll.change":
        config["interval_s"] = int(_number(given.get("interval_s", 30), 5, 86400, "interval_s"))
        watch = str(given.get("watch") or "").strip()
        if watch and not PATH.match(watch):
            raise Invalid("watch: ścieżka pola, np. body.temp.")
        config["watch"] = watch
        config["request"] = _request(given.get("request"), device)
    return {"type": kind, "config": config}


def _request(raw: Any, device: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("type") not in POLLED:
        raise Invalid("request: odczyt urządzenia w postaci {type, config}.")
    op = operations.validate(
        {"name": "poll", "type": raw["type"], "config": raw.get("config"), "params": [], "permission": "read"},
        device["kind"],
    )
    if op["permission"] != "read":
        raise Invalid("request: dozwolony jest tylko odczyt.")
    return {"type": op["type"], "config": op["config"]}


def _condition(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not PATH.match(str(raw.get("field", ""))):
        raise Invalid("Warunek: podaj nazwę pola komunikatu.")
    if raw.get("op") not in OPERATORS:
        raise Invalid(f"Warunek: op to {', '.join(OPERATORS)}.")
    value = raw.get("value")
    if raw["op"] != "exists" and not isinstance(value, (str, int, float, bool)):
        raise Invalid("Warunek: value to tekst, liczba albo true/false.")
    if raw["op"] in ("gt", "ge", "lt", "le") and _as_number(value) is None:
        raise Invalid("Warunek: porównanie wymaga liczby.")
    if isinstance(value, str):
        value = value[:500]
    return {"field": str(raw["field"]), "op": raw["op"], "value": None if raw["op"] == "exists" else value}


def validate(raw: Any, device: dict[str, Any]) -> dict[str, Any]:
    """Wyzwalacz w postaci kanonicznej albo ``Invalid`` z powodem."""
    if not isinstance(raw, dict):
        raise Invalid("Wyzwalacz musi być obiektem.")
    name = " ".join(str(raw.get("name") or "").split())[:120]
    event = " ".join(str(raw.get("event_name") or "").split())[:120]
    if not name or not event:
        raise Invalid("Podaj nazwę wyzwalacza i nazwę zdarzenia.")
    template = str(raw.get("template") or "").strip()
    if template:
        _template_parts(template)
    conditions = raw.get("conditions") or []
    if not isinstance(conditions, list) or len(conditions) > 10:
        raise Invalid("Warunki: lista do 10 pozycji.")
    clean = [_condition(c) for c in conditions]
    return {
        "name": name,
        "description": str(raw.get("description") or "")[:600],
        "event_name": event,
        "source": source(raw.get("source"), device),
        "template": template,
        "conditions": clean,
        #: tylko moment, w którym warunki zaczynają być spełnione (np. przekroczenie progu), a nie każdy komunikat
        "once": bool(raw.get("once")) and bool(clean),
        "cooldown_s": _number(raw.get("cooldown_s", 0), 0, 86400, "cooldown_s"),
    }


# ---------------------------------------------------------------- odczyt komunikatu


def _template_parts(template: str) -> list[str]:
    """Na przemian: stały tekst i nazwa pola. Dwa pola obok siebie nie mają granicy, więc są błędem."""
    if len(template) > 500 or "\n" in template:
        raise Invalid("Wzór: jeden wiersz do 500 znaków.")
    parts = FIELD.split(template)
    names = parts[1::2]
    if not names:
        raise Invalid("Wzór musi mieć choć jedno pole, np. T:{temp}.")
    if len(set(names)) != len(names) or any(not p for p in parts[2:-1:2]):
        raise Invalid("Wzór: pola mają różne nazwy i są rozdzielone tekstem.")
    return parts


def _value(text: str) -> Any:
    text = text.strip()
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", text):
        return int(text)
    if re.fullmatch(r"-?\d{1,15}\.\d{1,15}", text):
        return float(text)
    return text


def read_template(template: str, text: str) -> dict[str, Any] | None:
    """Pola z wiersza według wzoru albo ``None``, gdy wiersz do niego nie pasuje."""
    parts = _template_parts(template)
    start = text.find(parts[0])
    if start < 0:
        return None
    at = start + len(parts[0])
    out: dict[str, Any] = {}
    for name, literal in zip(parts[1::2], parts[2::2]):
        end = text.find(literal, at) if literal else len(text)
        if end < 0:
            return None
        out[name] = _value(text[at:end])
        at = end + len(literal)
    return out


def fields_of(trigger: dict[str, Any], message: dict[str, Any]) -> dict[str, Any] | None:
    """Pola komunikatu: gotowe, z obiektu JSON w tekście albo ze wzoru."""
    text = message.get("text")
    if not isinstance(text, str):
        return dict(message)
    if trigger["template"]:
        found = read_template(trigger["template"], text)
        return None if found is None else {**message, **found}
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return dict(message)
    return {**message, **data} if isinstance(data, dict) else dict(message)


_NOTHING = object()


def dig(data: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(data, dict) and part in data:
            data = data[part]
        elif isinstance(data, list) and part.isdigit() and int(part) < len(data):
            data = data[int(part)]
        else:
            return _NOTHING
    return data


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _holds(condition: dict[str, Any], fields: dict[str, Any]) -> bool:
    actual, op, wanted = dig(fields, condition["field"]), condition["op"], condition["value"]
    if op == "exists":
        return actual is not _NOTHING
    if actual is _NOTHING:
        return False
    if op == "contains":
        return any(str(v) == str(wanted) for v in actual) if isinstance(actual, list) else str(wanted) in str(actual)
    a, b = _as_number(actual), _as_number(wanted)
    if op in ("eq", "ne"):
        if a is not None and b is not None:
            same = a == b
        else:
            same = operations.as_text(actual) == operations.as_text(wanted)
        return same if op == "eq" else not same
    if a is None or b is None:
        return False
    return {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op]


class Gate:
    """Decyduje, które komunikaty stają się zdarzeniem. Jeden obiekt na działający wyzwalacz."""

    def __init__(self, trigger: dict[str, Any], device_name: str) -> None:
        self.trigger = trigger
        self.device_name = device_name
        self.met = False
        self.last: float | None = None
        self.sent: deque[float] = deque()
        #: komunikaty ponad limit na minutę
        self.dropped = 0

    def accept(self, message: dict[str, Any], now: float | None = None) -> dict[str, Any] | None:
        now = time.monotonic() if now is None else now
        fields = fields_of(self.trigger, message)
        if fields is None:
            return None
        before, self.met = self.met, all(_holds(c, fields) for c in self.trigger["conditions"])
        if not self.met or (self.trigger["once"] and before):
            return None
        if self.last is not None and now - self.last < self.trigger["cooldown_s"]:
            return None
        while self.sent and now - self.sent[0] >= 60:
            self.sent.popleft()
        if len(self.sent) >= MAX_PER_MINUTE:
            self.dropped += 1
            return None
        self.sent.append(now)
        self.last = now
        return self.payload(fields)

    def payload(self, fields: dict[str, Any]) -> dict[str, Any]:
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        return {"device": self.device_name, "time": stamp, **fields}


def try_out(trigger: dict[str, Any], messages: list[dict[str, Any]], device_name: str) -> dict[str, Any]:
    """Które z odebranych komunikatów spełniają wyzwalacz i jaki ładunek dostanie proces."""
    matches, sample, gate = [], None, Gate(trigger, device_name)
    for index, message in enumerate(messages):
        fields = fields_of(trigger, message)
        if fields is None or not all(_holds(c, fields) for c in trigger["conditions"]):
            continue
        matches.append(index)
        sample = gate.payload(fields)
    return {"matches": matches, "sample": sample}
