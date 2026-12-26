# SPDX-License-Identifier: Apache-2.0
"""Myszy, klawiatury i czytniki działające jak klawiatura: wykrywanie i odbieranie zdarzeń.

Windows: Raw Input, które podaje, z którego urządzenia przyszło zdarzenie. Linux: ``/dev/input/event*``.
Zdarzenia innych urządzeń są od razu pomijane.
"""

from __future__ import annotations

import ctypes
import re
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

Emit = Callable[[dict[str, Any]], None]
Ready = Callable[[], None]

#: czytnik kodów wysyła znaki co kilka milisekund, człowiek wolniej: dłuższa przerwa kasuje zebrany tekst
SCAN_GAP = 0.1
SCAN_MIN = 3
SCAN_MAX = 2000


class Scan:
    """Składa znaki z czytnika w jeden kod zakończony klawiszem Enter albo Tab."""

    def __init__(self) -> None:
        self.text = ""
        self.last = 0.0

    def add(self, char: str, now: float) -> str | None:
        if now - self.last > SCAN_GAP:
            self.text = ""
        self.last = now
        if char in "\r\n\t":
            code, self.text = self.text, ""
            return code if len(code) >= SCAN_MIN else None
        if char.isprintable() and len(self.text) < SCAN_MAX:
            self.text += char
        return None


# ---------------------------------------------------------------- Windows

#: flaga przycisku w RAWMOUSE → (przycisk, zdarzenie)
_MOUSE = {
    0x0001: ("left", "press"),
    0x0002: ("left", "release"),
    0x0004: ("right", "press"),
    0x0008: ("right", "release"),
    0x0010: ("middle", "press"),
    0x0020: ("middle", "release"),
}


def mouse_events(flags: int, data: int) -> list[dict[str, Any]]:
    out = [{"button": b, "action": a} for bit, (b, a) in _MOUSE.items() if flags & bit]
    side = "back" if data & 1 else "forward"
    if flags & 0x0040:
        out.append({"button": side, "action": "press"})
    if flags & 0x0080:
        out.append({"button": side, "action": "release"})
    if flags & 0x0400:
        delta = struct.unpack("h", struct.pack("H", data & 0xFFFF))[0]
        out.append({"button": "wheel", "action": "wheel", "direction": "up" if delta > 0 else "down"})
    return out


def _ids(path: str) -> tuple[str | None, str | None]:
    """Producent i model ze ścieżki HID: ``VID_046D&PID_C52B`` (USB) albo ``VID&02046D_PID&B034`` (Bluetooth)."""
    vid = re.search(r"VID(?:_|&[0-9A-F]{2})([0-9A-F]{4})", path, re.I)
    pid = re.search(r"PID[_&]([0-9A-F]{4})", path, re.I)
    return (vid.group(1).lower() if vid else None, pid.group(1).lower() if pid else None)


def _api() -> Any:
    """Biblioteki systemowe z typami argumentów (uchwyty mają 64 bity)."""
    from ctypes import wintypes as w

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetRawInputDeviceList.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.UINT), w.UINT]
    user32.GetRawInputDeviceInfoW.argtypes = [
        w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT),
    ]
    user32.GetRawInputData.argtypes = [
        w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT), w.UINT,
    ]
    user32.CreateWindowExW.argtypes = [
        w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, w.HWND, w.HANDLE, w.HINSTANCE, w.LPVOID,
    ]
    user32.CreateWindowExW.restype = w.HWND
    user32.RegisterRawInputDevices.argtypes = [ctypes.c_void_p, w.UINT, w.UINT]
    user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.GetKeyboardLayout.argtypes = [w.DWORD]
    user32.GetKeyboardLayout.restype = w.HANDLE
    user32.ToUnicodeEx.argtypes = [
        w.UINT, w.UINT, ctypes.c_char_p, w.LPWSTR, ctypes.c_int, w.UINT, w.HANDLE,
    ]
    user32.GetKeyNameTextW.argtypes = [w.LONG, w.LPWSTR, ctypes.c_int]
    return user32


def _raw_name(user32: Any, handle: Any) -> str:
    from ctypes import wintypes as w

    size = w.UINT(0)
    user32.GetRawInputDeviceInfoW(handle, 0x20000007, None, ctypes.byref(size))
    if not size.value:
        return ""
    buffer = ctypes.create_unicode_buffer(size.value + 1)
    user32.GetRawInputDeviceInfoW(handle, 0x20000007, buffer, ctypes.byref(size))
    return buffer.value


def _product(path: str) -> str:
    """Nazwa podana przez producenta. Otwarcie bez prawa odczytu, więc nie przeszkadza systemowi."""
    from ctypes import wintypes as w

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE,
    ]
    kernel32.CreateFileW.restype = w.HANDLE
    kernel32.CloseHandle.argtypes = [w.HANDLE]
    hid = ctypes.WinDLL("hid")
    hid.HidD_GetProductString.argtypes = [w.HANDLE, w.LPVOID, w.ULONG]
    hid.HidD_GetProductString.restype = ctypes.c_ubyte
    handle = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(127)
        ok = hid.HidD_GetProductString(handle, buffer, ctypes.sizeof(buffer))
        return buffer.value.strip() if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def _windows_devices() -> list[dict[str, Any]]:
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [("handle", w.HANDLE), ("type", w.DWORD)]

    user32 = _api()
    count = w.UINT(0)
    user32.GetRawInputDeviceList(None, ctypes.byref(count), ctypes.sizeof(Entry))
    entries = (Entry * (count.value + 8))()
    count = w.UINT(len(entries))
    got = user32.GetRawInputDeviceList(entries, ctypes.byref(count), ctypes.sizeof(Entry))
    out = []
    for entry in entries[: max(0, got)]:
        path = _raw_name(user32, entry.handle)
        # wirtualne urządzenia pulpitu zdalnego i przycisków laptopa to nie sprzęt
        if entry.type not in (0, 1) or not path or "RDP_" in path or "CONVERTEDDEVICE" in path.upper():
            continue
        vid, pid = _ids(path)
        out.append(
            {
                "path": path,
                "input": "mouse" if entry.type == 0 else "keyboard",
                "product": _product(path),
                "vid": vid,
                "pid": pid,
            }
        )
    return out


def _windows_listen(path: str, kind: str, on_event: Callable[[Any], None], ready: Ready) -> None:
    from ctypes import wintypes as w

    class Header(ctypes.Structure):
        _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("wparam", w.WPARAM)]

    class Mouse(ctypes.Structure):
        _fields_ = [
            ("header", Header), ("flags", w.USHORT), ("pad", w.USHORT), ("button_flags", w.USHORT),
            ("button_data", w.USHORT), ("raw", w.ULONG), ("x", w.LONG), ("y", w.LONG), ("extra", w.ULONG),
        ]

    class Keyboard(ctypes.Structure):
        _fields_ = [
            ("header", Header), ("make", w.USHORT), ("flags", w.USHORT), ("reserved", w.USHORT),
            ("vkey", w.USHORT), ("message", w.UINT), ("extra", w.ULONG),
        ]

    class Register(ctypes.Structure):
        _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("target", w.HWND)]

    user32 = _api()
    # okno tylko na komunikaty (HWND_MESSAGE), niewidoczne; INPUTSINK daje zdarzenia także w tle
    window = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, w.HWND(-3), None, None, None)
    if not window:
        raise OSError("Nie udało się rozpocząć nasłuchu (brak sesji użytkownika).")
    wanted = Register(1, 2 if kind == "mouse" else 6, 0x100, window)
    if not user32.RegisterRawInputDevices(ctypes.byref(wanted), 1, ctypes.sizeof(Register)):
        raise OSError("System odmówił nasłuchu urządzenia.")
    ready()
    names: dict[Any, bool] = {}
    layout = Mouse if kind == "mouse" else Keyboard
    message = w.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        if message.message == 0x00FF:  # WM_INPUT
            size = w.UINT(0)
            raw = w.HANDLE(message.lParam)
            user32.GetRawInputData(raw, 0x10000003, None, ctypes.byref(size), ctypes.sizeof(Header))
            buffer = ctypes.create_string_buffer(max(size.value, ctypes.sizeof(layout)))
            user32.GetRawInputData(
                raw, 0x10000003, buffer, ctypes.byref(size), ctypes.sizeof(Header)
            )
            data = layout.from_buffer(buffer)
            source = data.header.device
            if source not in names:
                if len(names) > 200:
                    names.clear()
                names[source] = _raw_name(user32, source).upper() == path.upper()
            if names[source]:
                on_event(data)
        user32.DispatchMessageW(ctypes.byref(message))


def _windows_run(path: str, source: str, wants: set[str], emit: Emit, ready: Ready) -> None:
    if source == "input.button":

        def on_mouse(data: Any) -> None:
            for event in mouse_events(data.button_flags, data.button_data):
                if event["action"] in wants:
                    emit(event)

        return _windows_listen(path, "mouse", on_mouse, ready)

    user32 = _api()
    state = bytearray(256)
    scan = Scan()

    def on_key(data: Any) -> None:
        vkey, up = data.vkey & 0xFF, bool(data.flags & 1)
        if vkey == 0xFF:
            return
        repeated = not up and bool(state[vkey])
        state[vkey] = 0 if up else 0x80
        if up or repeated:
            return
        if source == "input.key":
            name = ctypes.create_unicode_buffer(64)
            code = (data.make & 0xFF) << 16 | (1 << 24 if data.flags & 2 else 0)
            user32.GetKeyNameTextW(code, name, 64)
            emit({"key": name.value or f"vk{vkey}", "code": vkey})
            return
        text = ctypes.create_unicode_buffer(8)
        # flaga 4: bez zmiany stanu klawiatury systemu
        count = user32.ToUnicodeEx(
            vkey, data.make, bytes(state), text, 8, 4, user32.GetKeyboardLayout(0)
        )
        for char in text.value[: max(0, count)]:
            code_text = scan.add(char, time.monotonic())
            if code_text:
                emit({"code": code_text})

    return _windows_listen(path, "keyboard", on_key, ready)


# ---------------------------------------------------------------- Linux

_EVENT = struct.Struct("llHHi")
_BUTTONS = {0x110: "left", 0x111: "right", 0x112: "middle", 0x113: "back", 0x114: "forward"}
#: kody klawiszy linuksowych w układzie US: (kod pierwszego klawisza, znaki, znaki z Shiftem)
_ROWS = (
    (2, "1234567890-=", "!@#$%^&*()_+"),
    (16, "qwertyuiop[]", "QWERTYUIOP{}"),
    (30, "asdfghjkl;'`", 'ASDFGHJKL:"~'),
    (43, "\\zxcvbnm,./", "|ZXCVBNM<>?"),
)
_CHARS = {start + i: (a, b) for start, low, high in _ROWS for i, (a, b) in enumerate(zip(low, high))}
_CHARS |= {57: (" ", " "), 28: ("\n", "\n"), 96: ("\n", "\n"), 15: ("\t", "\t")}


def linux_devices(text: str) -> list[dict[str, Any]]:
    """Myszy i pełne klawiatury z ``/proc/bus/input/devices``."""
    out = []
    for block in text.split("\n\n"):
        name = re.search(r'^N: Name="(.*)"', block, re.M)
        handlers = re.search(r"^H: Handlers=(.*)$", block, re.M)
        event = re.search(r"\bevent\d+\b", handlers.group(1)) if handlers else None
        if not name or not handlers or not event:
            continue
        if re.search(r"\bmouse\d+\b", handlers.group(1)):
            kind = "mouse"
        elif "kbd" in handlers.group(1).split() and re.search(r"^B: EV=120013", block, re.M):
            kind = "keyboard"
        else:
            continue
        ids = re.search(r"Vendor=(\w+) Product=(\w+)", block)
        phys = re.search(r"^P: Phys=(.*)$", block, re.M)
        out.append(
            {
                "path": f"/dev/input/{event.group(0)}",
                "stable": f"{name.group(1)}|{phys.group(1) if phys else ''}",
                "input": kind,
                "product": name.group(1),
                "vid": ids.group(1) if ids else None,
                "pid": ids.group(2) if ids else None,
            }
        )
    return out


def linux_events(source: str, wants: set[str]) -> Callable[[int, int, int, float], list[dict[str, Any]]]:
    """Tłumaczy zdarzenia jądra (typ, kod, wartość) na komunikaty."""
    scan = Scan()
    shift: set[int] = set()

    def translate(kind: int, code: int, value: int, now: float) -> list[dict[str, Any]]:
        if source == "input.button":
            if kind == 1 and code in _BUTTONS and value in (0, 1):
                event = {"button": _BUTTONS[code], "action": "press" if value else "release"}
            elif kind == 2 and code == 8 and value:
                event = {"button": "wheel", "action": "wheel", "direction": "up" if value > 0 else "down"}
            else:
                return []
            return [event] if event["action"] in wants else []
        if kind != 1:
            return []
        if code in (42, 54):
            (shift.add if value else shift.discard)(code)
        if value != 1:
            return []
        chars = _CHARS.get(code)
        if source == "input.key":
            key = {28: "Enter", 96: "Enter", 57: "Space", 15: "Tab"}.get(code)
            return [{"key": key or (chars[0].upper() if chars else f"key{code}"), "code": code}]
        found = scan.add(chars[bool(shift)], now) if chars else None
        return [{"code": found}] if found else []

    return translate


def _linux_run(path: str, source: str, wants: set[str], emit: Emit, ready: Ready) -> None:
    translate = linux_events(source, wants)
    try:
        stream = open(path, "rb", buffering=0)  # noqa: SIM115
    except PermissionError:
        raise OSError("Brak prawa odczytu. Dodaj użytkownika XBPM do grupy input.") from None
    with stream:
        ready()
        while True:
            data = stream.read(_EVENT.size)
            if len(data) < _EVENT.size:
                raise OSError("Urządzenie odłączono.")
            _, _, kind, code, value = _EVENT.unpack(data)
            for event in translate(kind, code, value, time.monotonic()):
                emit(event)


# ---------------------------------------------------------------- wspólne


def devices() -> list[dict[str, Any]]:
    if sys.platform == "win32":
        return _windows_devices()
    if sys.platform.startswith("linux"):
        listing = Path("/proc/bus/input/devices")
        return linux_devices(listing.read_text(encoding="utf-8", errors="replace")) if listing.is_file() else []
    return []


def listen(path: str, source: str, wants: set[str], emit: Emit, ready: Ready) -> None:
    """Blokuje i oddaje zdarzenia jednego urządzenia."""
    if sys.platform == "win32":
        _windows_run(path, source, wants, emit, ready)
    elif sys.platform.startswith("linux"):
        _linux_run(path, source, wants, emit, ready)
    else:
        raise OSError("Nasłuch myszy i klawiatur działa na Windows i Linuksie.")
