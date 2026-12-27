# SPDX-License-Identifier: Apache-2.0
"""Gotowi wykonawcy operacji. Tylko biblioteka standardowa i pyserial: działają w procesie serwera MCP."""

from __future__ import annotations

import json
import os
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import time
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Any
from urllib.parse import urlencode

from udm_addon import discovery, operations, profiles
from udm_addon.arm import DeviceError

MAX_REPLY = 60_000
BUSY_PORT = "Port może być zajęty przez inny program albo przez nasłuch wyzwalacza."


def run(device: dict[str, Any], op: dict[str, Any], args: Any) -> Any:
    """Wykonuje operację. Zapis do urządzenia wymaga włączonej zgody na urządzeniu."""
    clean = operations.check_args(op, args)
    if op["type"] in profiles.TYPES:
        # ramię i kamera: zgodę na ruch sprawdza robot.py, na urządzeniu, które się rusza
        from udm_addon import robot

        try:
            return robot.execute(device, op, clean)
        except OSError as exc:
            raise DeviceError(f"Urządzenie nie odpowiada: {exc}. {BUSY_PORT}") from exc
    if op["permission"] != "read" and not device.get("allow_writes"):
        raise DeviceError(
            "Operacja zmienia stan urządzenia, a zapis jest wyłączony. "
            "Administrator włącza go w UDM na stronie urządzenia."
        )
    handler = HANDLERS[op["type"]]
    try:
        return handler(device, op["config"], clean)
    except PermissionError as exc:
        raise DeviceError(f"Brak dostępu do urządzenia. {BUSY_PORT}") from exc
    except (OSError, HTTPException, subprocess.TimeoutExpired) as exc:
        if op["type"].startswith("serial."):
            raise DeviceError(f"Urządzenie nie odpowiada: {exc}. {BUSY_PORT}") from exc
        raise DeviceError(f"Urządzenie nie odpowiada: {exc}") from exc


def _info(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    return {k: device.get(k) for k in ("name", "kind", "address", "info")}


# ---------------------------------------------------------------- port szeregowy


def port_of(device: dict[str, Any]) -> str:
    """Port mógł dostać inny numer po przełączeniu kabla: szukamy po numerze seryjnym."""
    serial_number = (device.get("info") or {}).get("serial_number")
    for found in discovery.serial_ports():
        if serial_number and found["info"].get("serial_number") == serial_number:
            return str(found["address"])
    return str(device["address"])


def _serial(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    import serial

    wait = config["wait_ms"] / 1000
    with serial.Serial(port_of(device), config["baud"], timeout=0.2, write_timeout=3) as port:
        if "send" in config:
            port.reset_input_buffer()
            command = operations.render_command(config["send"], args)
            port.write((command + config["line_ending"]).encode("utf-8"))
        data = bytearray()
        deadline = time.monotonic() + wait
        until = config.get("until", "").encode("utf-8")
        while time.monotonic() < deadline and len(data) < MAX_REPLY:
            data += port.read(port.in_waiting or 1)
            if until and until in data:
                break
    return {"reply": data.decode("utf-8", errors="replace")}


# ---------------------------------------------------------------- sieć


def _tcp(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    address = discovery.resolve_private(device["address"])
    command = operations.render_command(config["send"], args)
    data = bytearray()
    with socket.create_connection((address, config["port"]), timeout=5) as conn:
        conn.sendall((command + config["line_ending"]).encode("utf-8"))
        deadline = time.monotonic() + config["wait_ms"] / 1000
        while len(data) < MAX_REPLY:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            conn.settimeout(left)
            try:
                chunk = conn.recv(4096)
            except TimeoutError:
                break
            if not chunk:
                break
            data += chunk
    return {"reply": data.decode("utf-8", errors="replace")}


def _request(
    host: str, port: int, scheme: str, method: str, path: str, body: bytes | None,
    headers: dict[str, str],
) -> tuple[int, bytes]:
    """Żądanie do urządzenia pod sprawdzonym adresem. Przekierowań nie śledzimy."""
    address = discovery.resolve_private(host)
    if scheme == "https":
        # urządzenia w sieci lokalnej mają zwykle własny certyfikat
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        conn: HTTPConnection = HTTPSConnection(address, port, timeout=10, context=context)
    else:
        conn = HTTPConnection(address, port, timeout=10)
    try:
        conn.request(method, path, body=body, headers={"Host": host, **headers})
        response = conn.getresponse()
        return response.status, response.read(MAX_REPLY)
    finally:
        conn.close()


def _http(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    path = operations.render_path(config["path"], args)
    if query := config.get("query"):
        pairs = operations.render_json(query, args)
        path += ("&" if "?" in path else "?") + urlencode(pairs)
    body, headers = None, {}
    if "body" in config:
        body = json.dumps(operations.render_json(config["body"], args)).encode("utf-8")
        headers["Content-Type"] = "application/json"
    status, data = _request(
        device["address"], config["port"], config["scheme"], config["method"], path, body, headers
    )
    text = data.decode("utf-8", errors="replace")
    try:
        return {"status": status, "data": json.loads(text)}
    except ValueError:
        return {"status": status, "data": text}


# ---------------------------------------------------------------- IPP (RFC 8010/8011)


def _attribute(tag: int, name: str, value: str) -> bytes:
    n, v = name.encode(), value.encode()
    return bytes([tag]) + struct.pack(">H", len(n)) + n + struct.pack(">H", len(v)) + v


def ipp_request(operation: int, uri: str, requested: list[str]) -> bytes:
    out = struct.pack(">BBHI", 1, 1, operation, 1) + b"\x01"
    out += _attribute(0x47, "attributes-charset", "utf-8")
    out += _attribute(0x48, "attributes-natural-language", "en")
    out += _attribute(0x45, "printer-uri", uri)
    for index, value in enumerate(requested):
        out += _attribute(0x44, "requested-attributes" if index == 0 else "", value)
    return out + b"\x03"


def ipp_parse(data: bytes) -> tuple[int, list[tuple[int, dict[str, Any]]]]:
    """Status i grupy atrybutów ``(znacznik grupy, atrybuty)``. Obcięta odpowiedź daje to, co się zmieściło."""
    if len(data) < 8:
        raise DeviceError("Odpowiedź IPP jest za krótka.")
    status = struct.unpack(">H", data[2:4])[0]
    groups: list[tuple[int, dict[str, Any]]] = []
    pos, name = 8, ""
    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == 0x03:
            break
        if tag < 0x10:
            groups.append((tag, {}))
            name = ""
            continue
        if pos + 2 > len(data):
            break
        length = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if length:
            name = data[pos : pos + length].decode("utf-8", errors="replace")
        pos += length
        if pos + 2 > len(data):
            break
        length = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        raw = data[pos : pos + length]
        pos += length
        if not groups or not name:
            continue
        value: Any
        if tag in (0x21, 0x23) and len(raw) == 4:
            value = struct.unpack(">i", raw)[0]
        elif tag == 0x22 and len(raw) == 1:
            value = bool(raw[0])
        else:
            value = raw.decode("utf-8", errors="replace")
        attrs = groups[-1][1]
        if length and name in attrs:
            attrs[name] = [*attrs[name], value] if isinstance(attrs[name], list) else [attrs[name], value]
        else:
            attrs[name] = value
    return status, groups


def _ipp(device: dict[str, Any], config: dict[str, Any], operation: int, requested: list[str]) -> Any:
    uri = f"ipp://{device['address']}:{config['port']}{config['path']}"
    code, data = _request(
        device["address"], config["port"], "http", "POST", config["path"],
        ipp_request(operation, uri, requested), {"Content-Type": "application/ipp"},
    )
    if code != 200:
        raise DeviceError(f"Drukarka odpowiedziała kodem HTTP {code}.")
    status, groups = ipp_parse(data)
    if status >= 0x0400:
        raise DeviceError(f"Drukarka odrzuciła zapytanie IPP (0x{status:04x}).")
    return groups


def _ipp_status(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    requested = [
        "printer-name", "printer-make-and-model", "printer-state", "printer-state-reasons",
        "printer-is-accepting-jobs", "queued-job-count", "marker-names", "marker-levels",
    ]
    groups = _ipp(device, config, 0x000B, requested)
    return next((attrs for tag, attrs in groups if tag == 0x04), {})


def _ipp_jobs(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    requested = ["job-id", "job-name", "job-state", "job-originating-user-name"]
    groups = _ipp(device, config, 0x000A, requested)
    return {"jobs": [attrs for tag, attrs in groups if tag == 0x02]}


# ---------------------------------------------------------------- drukarka w systemie


def _windows(script: str, device: dict[str, Any], **extra: str) -> str:
    env = {**os.environ, "UDM_PRINTER": str(device["address"]), **extra}
    try:
        return discovery.powershell(script, env=env)
    except RuntimeError as exc:
        raise DeviceError(str(exc)) from exc


def _cups(args: list[str], data: str | None = None) -> str:
    exe = shutil.which(args[0])
    if not exe:
        raise DeviceError(f"Na serwerze nie ma polecenia {args[0]} (CUPS).")
    done = subprocess.run(  # noqa: S603 - nazwa drukarki i numer zadania, bez powłoki
        [exe, *args[1:]], input=data, capture_output=True, text=True, errors="replace", timeout=30
    )
    if done.returncode:
        raise DeviceError(done.stderr.strip()[:500])
    return done.stdout


def _printer_status(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    if sys.platform == "win32":
        out = _windows(
            "Get-Printer -Name ([WildcardPattern]::Escape($env:UDM_PRINTER)) | "
            "Select-Object Name,@{n='Status';e={\"$($_.PrinterStatus)\"}},JobCount,DriverName,PortName | "
            "ConvertTo-Json -Compress",
            device,
        )
        return json.loads(out)
    return {"status": _cups(["lpstat", "-l", "-p", device["address"]])}


def _printer_jobs(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    if sys.platform == "win32":
        out = _windows(
            "Get-PrintJob -PrinterName $env:UDM_PRINTER | "
            "Select-Object Id,DocumentName,UserName,TotalPages,@{n='Status';e={\"$($_.JobStatus)\"}} | "
            "ConvertTo-Json -Compress",
            device,
        )
        jobs = json.loads(out or "[]")
        return {"jobs": jobs if isinstance(jobs, list) else [jobs]}
    return {"jobs": _cups(["lpstat", "-o", device["address"]]).splitlines()}


def _print_text(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    if sys.platform == "win32":
        _windows(
            "$env:UDM_TEXT | Out-Printer -Name $env:UDM_PRINTER", device, UDM_TEXT=args["text"]
        )
    else:
        _cups(["lp", "-d", device["address"]], args["text"])
    return {"sent": True}


def _cancel_job(device: dict[str, Any], config: dict[str, Any], args: dict[str, Any]) -> Any:
    if sys.platform == "win32":
        _windows(
            "Remove-PrintJob -PrinterName $env:UDM_PRINTER -ID ([int]$env:UDM_JOB)",
            device,
            UDM_JOB=str(args["job_id"]),
        )
    else:
        _cups(["cancel", f"{device['address']}-{int(args['job_id'])}"])
    return {"cancelled": True}


HANDLERS = {
    "device.info": _info,
    "serial.exchange": _serial,
    "serial.read": _serial,
    "tcp.exchange": _tcp,
    "http.request": _http,
    "ipp.status": _ipp_status,
    "ipp.jobs": _ipp_jobs,
    "printer.status": _printer_status,
    "printer.jobs": _printer_jobs,
    "printer.print_text": _print_text,
    "printer.cancel_job": _cancel_job,
}
