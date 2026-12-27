# SPDX-License-Identifier: Apache-2.0
"""Wykrywanie urządzeń komputera, na którym działa XBPM: porty szeregowe, USB, drukarki systemowe i sieć."""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from udm_addon import inputs

log = logging.getLogger("abpm.udm")

NETWORK_PORTS = {
    80: "http",
    443: "https",
    515: "lpr",
    631: "ipp",
    1883: "mqtt",
    4408: "klipper-web",
    4520: "xbpm-arm",
    5000: "octoprint",
    7125: "moonraker",
    8080: "http-alt",
    9100: "raw",
}
MAX_SCAN_HOSTS = 254
#: kolejki, które nie są urządzeniami
VIRTUAL_PRINTER_PORTS = ("PORTPROMPT:", "NUL:", "SHRFAX:", "XPSPORT:")
VIRTUAL_PRINTERS = ("onenote", "microsoft print to pdf", "microsoft xps", "fax")
CACHE_SECONDS = 8.0

_cache: tuple[float, list[dict[str, Any]]] | None = None


def _device(kind: str, key: str, name: str, address: str, **info: Any) -> dict[str, Any]:
    return {
        "key": f"{kind}:{key}",
        "kind": kind,
        "name": name or address,
        "address": address,
        "info": {k: v for k, v in info.items() if v not in (None, "")},
    }


def _run(args: list[str], timeout: float = 25.0) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - stałe polecenia systemowe
            args, capture_output=True, timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired):
        log.warning("Polecenie wykrywania nie odpowiedziało: %s", args[0])
        return ""
    return done.stdout.decode("utf-8", errors="replace") if done.returncode == 0 else ""


def powershell(script: str, env: dict[str, str] | None = None, timeout: float = 25.0) -> str:
    """Stały skrypt PowerShell. Dane od użytkownika idą wyłącznie przez zmienne środowiskowe."""
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        raise RuntimeError("Na serwerze nie ma PowerShella.")
    prefix = "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    done = subprocess.run(  # noqa: S603
        [exe, "-NoProfile", "-NonInteractive", "-Command", prefix + script],
        capture_output=True,
        timeout=timeout,
        env=None if env is None else env,
    )
    if done.returncode:
        raise RuntimeError(done.stderr.decode("utf-8", errors="replace").strip()[:500])
    return done.stdout.decode("utf-8", errors="replace")


def _json_rows(text: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    rows = data if isinstance(data, list) else [data]
    return [r for r in rows if isinstance(r, dict)]


def serial_ports() -> list[dict[str, Any]]:
    try:
        from serial.tools import list_ports
    except ImportError:
        log.warning("Brak biblioteki pyserial, porty szeregowe pominięte")
        return []
    out = []
    for p in list_ports.comports():
        if p.vid is None and sys.platform != "win32":
            continue  # wbudowane /dev/ttyS* bez urządzenia
        stable = f"{p.vid:04x}:{p.pid:04x}:{p.serial_number}" if p.serial_number else p.device
        out.append(
            _device(
                "serial",
                stable,
                p.description,
                p.device,
                manufacturer=p.manufacturer,
                product=p.product,
                serial_number=p.serial_number,
                vid=None if p.vid is None else f"{p.vid:04x}",
                pid=None if p.pid is None else f"{p.pid:04x}",
            )
        )
    return out


def input_devices() -> list[dict[str, Any]]:
    """Myszy, klawiatury i czytniki działające jak klawiatura."""
    out = []
    for d in inputs.devices():
        label = "Mysz" if d["input"] == "mouse" else "Klawiatura"
        ident = f"{label} {d['vid']}:{d['pid']}" if d["vid"] and d["pid"] else label
        name = f"{d['product']} ({label.lower()})" if d["product"] else ident
        out.append(
            _device(
                "input", d.get("stable", d["path"]).upper(), name, d["path"],
                input=d["input"], vid=d["vid"], pid=d["pid"],
            )
        )
    return out


def _windows_usb() -> list[dict[str, Any]]:
    script = (
        "Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\\*' } | "
        "Select-Object FriendlyName,InstanceId,Class,Manufacturer,Status | ConvertTo-Json -Compress"
    )
    out = []
    cameras = set()
    for row in sorted(_json_rows(powershell(script)), key=lambda r: str(r.get("InstanceId", ""))):
        instance, name = str(row.get("InstanceId", "")), str(row.get("FriendlyName") or "")
        camera = row.get("Class") == "Camera"
        if camera:  # kamera laptopa bywa częścią urządzenia złożonego, a druga część to czujnik podczerwieni
            ident = re.sub(r"&MI_\w+", "", instance).rsplit("&", 2)[0]
            if ident in cameras:
                continue
            cameras.add(ident)
        # koncentratory i części urządzeń złożonych to nie osobne urządzenia; porty COM są na liście szeregowej
        if (
            row.get("Class") in ("USB", "Ports", "HIDClass", "Mouse", "Keyboard")
            or ("&MI_" in instance and not camera)
            or "hub" in name.lower()
        ):
            continue
        out.append(
            _device(
                "usb",
                instance,
                name,
                instance,
                manufacturer=row.get("Manufacturer"),
                device_class=row.get("Class"),
                status=row.get("Status"),
            )
        )
    return out


def _linux_usb() -> list[dict[str, Any]]:
    out = []
    for folder in Path("/sys/bus/usb/devices").glob("*"):

        def read(name: str, base: Path = folder) -> str:
            try:
                return (base / name).read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                return ""

        if read("bDeviceClass") == "09" or not read("product"):
            continue
        ident = f"{read('idVendor')}:{read('idProduct')}:{read('serial') or folder.name}"
        out.append(
            _device(
                "usb", ident, read("product"), folder.name, manufacturer=read("manufacturer"),
                device_class="Camera" if any(folder.glob("*/video4linux/video*")) else "",
            )
        )
    return out


def _mac_usb() -> list[dict[str, Any]]:
    try:
        tree = json.loads(_run(["system_profiler", "SPUSBDataType", "-json"]) or "{}")
    except ValueError:
        return []
    out: list[dict[str, Any]] = []

    def walk(items: list[dict[str, Any]]) -> None:
        for item in items:
            if item.get("vendor_id"):
                ident = f"{item.get('vendor_id')}:{item.get('product_id')}:{item.get('serial_num', '')}"
                out.append(
                    _device("usb", ident, str(item.get("_name", "")), ident,
                            manufacturer=item.get("manufacturer"))
                )
            walk(item.get("_items", []))

    walk(tree.get("SPUSBDataType", []))
    return out


def _windows_printers() -> list[dict[str, Any]]:
    script = (
        "Get-CimInstance Win32_Printer | Select-Object Name,DriverName,PortName,WorkOffline,Location | "
        "ConvertTo-Json -Compress"
    )
    out = []
    for row in _json_rows(powershell(script)):
        name, port = str(row.get("Name", "")), str(row.get("PortName", ""))
        if port.upper() in VIRTUAL_PRINTER_PORTS or any(v in name.lower() for v in VIRTUAL_PRINTERS):
            continue
        device = _device(
            "printer", name, name, name,
            driver=row.get("DriverName"), port=port, location=row.get("Location"),
        )
        device["online"] = not row.get("WorkOffline")
        out.append(device)
    return out


def _cups_printers() -> list[dict[str, Any]]:
    if not shutil.which("lpstat"):
        return []
    out = []
    for line in _run(["lpstat", "-p"]).splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0] == "printer":
            device = _device("printer", parts[1], parts[1], parts[1])
            device["online"] = "disabled" not in line
            out.append(device)
    return out


def _safe(source: Any) -> list[dict[str, Any]]:
    try:
        return list(source())
    except Exception:  # jedno źródło nie może zabrać całej listy
        log.warning("Wykrywanie nieudane: %s", source.__name__, exc_info=True)
        return []


def _sources() -> dict[str, Any]:
    if sys.platform == "win32":
        usb, printer = _windows_usb, _windows_printers
    elif sys.platform == "darwin":
        usb, printer = _mac_usb, _cups_printers
    else:
        usb, printer = _linux_usb, _cups_printers
    return {"serial": serial_ports, "usb": usb, "printer": printer, "input": input_devices}


def is_present(device: dict[str, Any]) -> bool:
    """Czy urządzenie jest teraz podłączone. Nieudane sprawdzenie zgłasza błąd, bo to nie odłączenie."""
    if device["kind"] == "network":
        ports = (device.get("info") or {}).get("ports") or list(NETWORK_PORTS)
        address = resolve_private(device["address"])
        with ThreadPoolExecutor(len(ports)) as pool:
            return any(pool.map(lambda p: port_open(address, p, 2), ports))
    found = _sources()[device["kind"]]()
    return any(d["key"] == device["key"] and d.get("online", True) for d in found)


def local_devices(refresh: bool = False) -> list[dict[str, Any]]:
    """Urządzenia obecne teraz. ``online`` domyślnie prawda, bo system je widzi."""
    global _cache
    if not refresh and _cache and time.monotonic() - _cache[0] < CACHE_SECONDS:
        return _cache[1]
    sources = list(_sources().values())
    with ThreadPoolExecutor(len(sources)) as pool:
        found = [d for rows in pool.map(_safe, sources) for d in rows]
    for device in found:
        device.setdefault("online", True)
    _cache = (time.monotonic(), found)
    return found


# ---------------------------------------------------------------- sieć


def resolve_private(host: str) -> str:
    """Adres urządzenia musi leżeć w sieci lokalnej: UDM nie łączy się z Internetem."""
    host = host.strip()
    if not host or any(c in host for c in "/\\@?#: \t"):
        raise ValueError("Podaj sam adres IP albo nazwę hosta.")
    try:
        address = ipaddress.ip_address(socket.gethostbyname(host))
    except (OSError, ValueError):
        raise ValueError(f"Nie znaleziono hosta {host}.") from None
    if not address.is_private or address.is_link_local or address.is_unspecified:
        raise ValueError("Dozwolone są tylko adresy z sieci lokalnej.")
    return str(address)


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe(host: str) -> list[int]:
    address = resolve_private(host)
    with ThreadPoolExecutor(len(NETWORK_PORTS)) as pool:
        states = pool.map(lambda p: port_open(address, p), NETWORK_PORTS)
    return [port for port, is_open in zip(NETWORK_PORTS, states) if is_open]


def network_device(host: str, ports: list[int], name: str = "") -> dict[str, Any]:
    device = _device(
        "network", host.strip().lower(), name or host, host.strip(),
        ports=ports, services=[NETWORK_PORTS[p] for p in ports if p in NETWORK_PORTS],
    )
    device["online"] = bool(ports)
    return device


def scan(cidr: str) -> list[dict[str, Any]]:
    try:
        network = ipaddress.ip_network(cidr.strip(), strict=False)
    except ValueError:
        raise ValueError("Podaj zakres w postaci 192.168.1.0/24.") from None
    if network.version != 4 or not network.is_private or network.num_addresses > MAX_SCAN_HOSTS + 2:
        raise ValueError("Dozwolona jest sieć lokalna do 254 adresów (maska /24 albo węższa).")
    hosts = [str(h) for h in network.hosts()]
    with ThreadPoolExecutor(16) as pool:
        ports = list(pool.map(probe, hosts))
    return [network_device(h, p) for h, p in zip(hosts, ports) if p]
