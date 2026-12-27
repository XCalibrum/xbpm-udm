# SPDX-License-Identifier: Apache-2.0
"""Operacje urządzenia: opis (to, co proponuje AI), walidacja i podstawianie parametrów.

AI nie pisze kodu. Operacja to dane dla jednego z gotowych wykonawców (``executors.py``), a parametry
mają typy i granice sprawdzane przed każdym wywołaniem.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from udm_addon import profiles

PERMISSIONS = ("read", "control", "critical")
PARAM_TYPES = ("string", "integer", "number", "boolean")
NAME = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
PARAM = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]{0,30})\}")
MAX_OPERATIONS = 40
MAX_TEXT = 4000
BAUDS = (9600, 19200, 38400, 57600, 115200, 230400, 250000, 460800, 921600)
METHODS = ("GET", "POST", "PUT", "DELETE")
LINE_ENDINGS = ("\n", "\r\n", "\r", "")

#: typ operacji → rodzaje urządzeń, które ją obsługują, i opis konfiguracji dla AI
TYPES: dict[str, tuple[tuple[str, ...], str]] = {
    "device.info": (("serial", "usb", "printer", "network", "input"), "Informacje o urządzeniu. config: {}"),
    "serial.exchange": (
        ("serial",),
        "Wysyła komendę na port szeregowy i czyta odpowiedź. config: {baud, send, line_ending, wait_ms, until}",
    ),
    "serial.read": (("serial",), "Czyta to, co urządzenie samo wysyła. config: {baud, wait_ms}"),
    "tcp.exchange": (
        ("network",),
        "Wysyła tekst na port TCP i czyta odpowiedź (np. SCPI). config: {port, send, line_ending, wait_ms}",
    ),
    "http.request": (
        ("network",),
        "Żądanie HTTP do urządzenia. config: {scheme, port, method, path, query, body}",
    ),
    "ipp.status": (("network",), "Stan i materiały drukarki przez IPP. config: {port, path}"),
    "ipp.jobs": (("network",), "Kolejka wydruków przez IPP. config: {port, path}"),
    "printer.status": (("printer",), "Stan kolejki drukarki w systemie. config: {}"),
    "printer.jobs": (("printer",), "Zadania w kolejce drukarki. config: {}"),
    "printer.print_text": (("printer",), "Drukuje tekst z parametru `text`. config: {}"),
    "printer.cancel_job": (("printer",), "Anuluje zadanie o numerze z parametru `job_id`. config: {}"),
}
#: parametry, które dany typ musi mieć
REQUIRED_PARAMS = {
    "printer.print_text": {"text": "string"},
    "printer.cancel_job": {"job_id": "integer"},
}


class Invalid(ValueError):
    pass


def types_for(kind: str) -> dict[str, str]:
    return {name: text for name, (kinds, text) in TYPES.items() if kind in kinds}


def _int(value: Any, low: int, high: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Invalid(f"{what}: liczba od {low} do {high}.")
    return value


def _param(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not PARAM.match(str(raw.get("name", ""))):
        raise Invalid("Niepoprawna nazwa parametru.")
    if raw.get("type") not in PARAM_TYPES:
        raise Invalid(f"Parametr {raw['name']}: nieznany typ.")
    out: dict[str, Any] = {
        "name": raw["name"],
        "type": raw["type"],
        "description": str(raw.get("description", ""))[:300],
        "required": bool(raw.get("required", True)),
    }
    for bound in ("minimum", "maximum"):
        value = raw.get(bound)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[bound] = value
    values = raw.get("enum")
    if isinstance(values, list) and values:
        out["enum"] = [v for v in values[:50] if isinstance(v, (str, int, float))]
    if out["type"] == "string":
        limit = raw.get("max_length")
        out["max_length"] = min(limit, MAX_TEXT) if isinstance(limit, int) and limit > 0 else 200
    return out


def _config(kind: str, raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if kind.startswith("serial."):
        baud = raw.get("baud", 115200)
        if baud not in BAUDS:
            raise Invalid("Nieobsługiwana prędkość portu (baud).")
        out["baud"] = baud
    if kind in ("serial.exchange", "serial.read", "tcp.exchange"):
        out["wait_ms"] = _int(raw.get("wait_ms", 2000), 0, 30000, "wait_ms")
    if kind in ("serial.exchange", "tcp.exchange"):
        send = raw.get("send")
        if not isinstance(send, str) or not send or len(send) > 500 or "\n" in send or "\r" in send:
            raise Invalid("send: jedna komenda, do 500 znaków, bez końców wiersza.")
        ending = raw.get("line_ending", "\n")
        if ending not in LINE_ENDINGS:
            raise Invalid("Nieznany koniec wiersza.")
        out |= {"send": send, "line_ending": ending}
    if kind == "serial.exchange" and isinstance(raw.get("until"), str):
        out["until"] = raw["until"][:40]
    if kind == "tcp.exchange":
        out["port"] = _int(raw.get("port"), 1, 65535, "port")
    if kind.startswith("ipp."):
        out["port"] = _int(raw.get("port", 631), 1, 65535, "port")
        out["path"] = clean_path(raw.get("path", "/ipp/print"))
    if kind == "http.request":
        scheme, method = raw.get("scheme", "http"), str(raw.get("method", "GET")).upper()
        if scheme not in ("http", "https") or method not in METHODS:
            raise Invalid("Niepoprawny schemat albo metoda HTTP.")
        out |= {
            "scheme": scheme,
            "method": method,
            "port": _int(raw.get("port", 443 if scheme == "https" else 80), 1, 65535, "port"),
            "path": clean_path(raw.get("path")),
        }
        for field in ("query", "body"):
            value = raw.get(field)
            if value:
                if not isinstance(value, dict):
                    raise Invalid(f"{field}: obiekt JSON.")
                out[field] = value
    return out


def clean_path(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value.startswith("/")
        or value.startswith("//")
        or len(value) > 500
        or any(c in value for c in "\\#@ \t\r\n")
        or ".." in value.split("?")[0].split("/")
    ):
        raise Invalid("path: ścieżka zaczynająca się od / bez .. i spacji.")
    return value


def _placeholders(value: Any) -> set[str]:
    if isinstance(value, str):
        return set(PLACEHOLDER.findall(value))
    if isinstance(value, dict):
        return set().union(set(), *(_placeholders(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(set(), *(_placeholders(v) for v in value))
    return set()


def validate(raw: Any, device_kind: str) -> dict[str, Any]:
    """Operacja w postaci kanonicznej albo ``Invalid`` z powodem."""
    if not isinstance(raw, dict):
        raise Invalid("Operacja musi być obiektem.")
    name = str(raw.get("name", ""))
    if not NAME.match(name):
        raise Invalid("Nazwa: małe litery, cyfry i _ (od 2 znaków).")
    kind = str(raw.get("type", ""))
    if kind in profiles.TYPES:
        # gotowe operacje: parametry i poziom daje kod, z wpisu bierzemy tylko nazwę i opis
        if kind not in profiles.allowed_for(device_kind):
            raise Invalid(f"Typ „{kind}” nie działa dla tego urządzenia.")
        permission, fixed = profiles.TYPES[kind]
        return {
            "name": name,
            "title": str(raw.get("title") or name)[:120],
            "description": str(raw.get("description", ""))[:600],
            "permission": permission,
            "type": kind,
            "params": [dict(p) for p in fixed],
            "config": {},
        }
    if kind not in types_for(device_kind):
        raise Invalid(f"Typ „{kind}” nie działa dla tego urządzenia.")
    params = [_param(p) for p in raw.get("params") or []][:12]
    declared = {p["name"]: p["type"] for p in params}
    if len(declared) != len(params):
        raise Invalid("Powtórzony parametr.")
    for need, need_type in REQUIRED_PARAMS.get(kind, {}).items():
        if declared.get(need) != need_type:
            raise Invalid(f"Typ {kind} wymaga parametru {need} ({need_type}).")
    config = _config(kind, raw.get("config") or {})
    used = _placeholders({k: config.get(k) for k in ("send", "path", "query", "body")})
    if missing := used - set(declared):
        raise Invalid(f"Brak opisu parametru {sorted(missing)[0]}.")
    for p in params:
        if p["name"] in used and not p["required"]:
            p["required"] = True  # nie ma czym zastąpić brakującej wartości

    permission = raw.get("permission", "control")
    if permission not in PERMISSIONS:
        permission = "control"
    # AI nie może obniżyć poziomu tego, co na pewno albo możliwie coś zmienia
    writes = (
        kind in ("printer.print_text", "printer.cancel_job")
        or (kind == "http.request" and config["method"] != "GET")
        or (kind in ("serial.exchange", "tcp.exchange") and bool(params))
    )
    if writes and permission == "read":
        permission = "control"
    return {
        "name": name,
        "title": str(raw.get("title") or name)[:120],
        "description": str(raw.get("description", ""))[:600],
        "permission": permission,
        "type": kind,
        "params": params,
        "config": config,
    }


def validate_all(raw: Any, device_kind: str) -> tuple[list[dict[str, Any]], list[str]]:
    good: list[dict[str, Any]] = []
    problems: list[str] = []
    for item in (raw if isinstance(raw, list) else [])[:MAX_OPERATIONS]:
        label = str(item.get("name", "?")) if isinstance(item, dict) else "?"
        try:
            op = validate(item, device_kind)
        except (Invalid, TypeError, AttributeError) as exc:
            problems.append(f"{label}: {exc}")
            continue
        if any(o["name"] == op["name"] for o in good):
            problems.append(f"{label}: powtórzona nazwa")
            continue
        good.append(op)
    return good, problems


def input_schema(op: dict[str, Any]) -> dict[str, Any]:
    properties = {}
    for p in op["params"]:
        prop: dict[str, Any] = {"type": p["type"], "description": p["description"]}
        for source, target in (("minimum", "minimum"), ("maximum", "maximum"), ("enum", "enum"),
                               ("max_length", "maxLength")):
            if source in p:
                prop[target] = p[source]
        properties[p["name"]] = prop
    return {
        "type": "object",
        "properties": properties,
        "required": [p["name"] for p in op["params"] if p["required"]],
        "additionalProperties": False,
    }


def check_args(op: dict[str, Any], args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise Invalid("Argumenty muszą być obiektem.")
    params = {p["name"]: p for p in op["params"]}
    if unknown := set(args) - set(params):
        raise Invalid(f"Nieznany argument „{sorted(unknown)[0]}”.")
    out: dict[str, Any] = {}
    for name, p in params.items():
        if name not in args:
            if p["required"]:
                raise Invalid(f"Brak argumentu „{name}”.")
            continue
        value = args[name]
        expected = {"string": str, "integer": int, "number": (int, float), "boolean": bool}[p["type"]]
        if not isinstance(value, expected) or (p["type"] != "boolean" and isinstance(value, bool)):
            raise Invalid(f"Argument „{name}”: oczekiwany typ {p['type']}.")
        if p["type"] in ("integer", "number"):
            if value != value or value in (float("inf"), float("-inf")):
                raise Invalid(f"Argument „{name}”: niepoprawna liczba.")
            if value < p.get("minimum", value) or value > p.get("maximum", value):
                raise Invalid(f"Argument „{name}” jest poza zakresem.")
        if "enum" in p and value not in p["enum"]:
            raise Invalid(f"Argument „{name}”: dozwolone {p['enum']}.")
        if isinstance(value, str) and len(value) > p["max_length"]:
            raise Invalid(f"Argument „{name}” jest za długi.")
        out[name] = value
    return out


def as_text(value: Any) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def render_command(template: str, args: dict[str, Any]) -> str:
    """Komenda dla portu: wartość nie może dodać drugiej komendy ani znaków sterujących."""
    for value in args.values():
        if isinstance(value, str) and not value.isprintable():
            raise Invalid("Argument zawiera niedozwolone znaki.")
    return PLACEHOLDER.sub(lambda m: as_text(args[m.group(1)]), template)


def render_path(template: str, args: dict[str, Any]) -> str:
    def value(match: re.Match[str]) -> str:
        text = as_text(args[match.group(1)])
        if text in (".", ".."):
            raise Invalid("Niedozwolona wartość w ścieżce.")
        return quote(text, safe="")

    return PLACEHOLDER.sub(value, template)


def render_json(template: Any, args: dict[str, Any]) -> Any:
    """``"{temp}"`` jako cała wartość zachowuje typ parametru, w dłuższym tekście staje się napisem."""
    if isinstance(template, dict):
        return {k: render_json(v, args) for k, v in template.items()}
    if isinstance(template, list):
        return [render_json(v, args) for v in template]
    if isinstance(template, str):
        whole = PLACEHOLDER.fullmatch(template)
        if whole:
            return args[whole.group(1)]
        return PLACEHOLDER.sub(lambda m: as_text(args[m.group(1)]), template)
    return template
