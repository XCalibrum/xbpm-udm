# SPDX-License-Identifier: Apache-2.0
"""Programy pomocnicze: czy są na serwerze i jak je zainstalować.

Polecenia są stałe i uruchamia je tylko administrator przyciskiem. AI doradza, ale nic nie instaluje.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

#: program → źródła, które go wymagają, i instalacja w systemach
HELPERS: dict[str, dict[str, Any]] = {
    "ffmpeg": {
        "sources": ("camera.motion",),
        "winget": "Gyan.FFmpeg",
        "url": "https://ffmpeg.org/download.html",
        "darwin": "brew install ffmpeg",
        "linux": "sudo apt install ffmpeg",
    },
}
_WINGET = (
    "--exact", "--silent", "--scope", "user", "--disable-interactivity",
    "--accept-source-agreements", "--accept-package-agreements",
)

_guard = threading.Lock()
#: trwające i nieudane instalacje: program → ``{"busy": bool, "error": tekst}``
_state: dict[str, dict[str, Any]] = {}


def find(name: str) -> str | None:
    """Ścieżka programu. Świeżo zainstalowanego przez winget nie ma jeszcze w PATH działającego XBPM."""
    if found := shutil.which(name):
        return found
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or not local:
        return None
    root = Path(local) / "Microsoft" / "WinGet"
    link = root / "Links" / f"{name}.exe"
    if link.is_file():
        return str(link)
    package = HELPERS[name]["winget"]
    return next((str(p) for p in root.glob(f"Packages/{package}_*/**/{name}.exe")), None)


def command(name: str) -> str:
    if sys.platform == "win32":
        return f"winget install --id {HELPERS[name]['winget']} --exact"
    return str(HELPERS[name]["darwin" if sys.platform == "darwin" else "linux"])


def missing(source: str) -> list[dict[str, Any]]:
    """Brakujące programy źródła. ``can_install``: da się to zrobić przyciskiem, bez hasła administratora systemu."""
    return [
        {
            "name": name,
            "command": command(name),
            "url": helper["url"],
            "can_install": sys.platform == "win32" and shutil.which("winget") is not None,
            **_state.get(name, {"busy": False, "error": None}),
        }
        for name, helper in HELPERS.items()
        if source in helper["sources"] and find(name) is None
    ]


def _online() -> bool:
    """Czy serwer dosięga źródła pakietów winget."""
    try:
        with socket.create_connection(("cdn.winget.microsoft.com", 443), timeout=5):
            return True
    except OSError:
        return False


def by_hand(name: str) -> str:
    return (
        f"Serwer XBPM nie ma dostępu do Internetu. Pobierz {name} na innym komputerze ({HELPERS[name]['url']}), "
        f"skopiuj go na serwer, dodaj folder z plikiem {name}.exe do zmiennej PATH i uruchom XBPM ponownie."
    )


def _install(name: str, winget: str) -> None:
    error = None
    try:
        done = subprocess.run(  # noqa: S603 - stałe polecenie z HELPERS
            [winget, "install", "--id", HELPERS[name]["winget"], *_WINGET],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=900,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if find(name) is None:
            output = done.stdout.decode("utf-8", errors="replace").strip()
            error = output[-400:] or f"winget zakończył się kodem {done.returncode}."
            if not _online():
                error = by_hand(name)
    except (OSError, subprocess.TimeoutExpired) as exc:
        error = str(exc)
    _state[name] = {"busy": False, "error": error}


def install(name: str) -> None:
    """Rozpoczyna instalację w tle. Postęp widać w ``missing``."""
    winget = shutil.which("winget")
    if name not in HELPERS or sys.platform != "win32" or not winget:
        raise ValueError("Tego programu nie da się zainstalować przyciskiem. Użyj podanego polecenia.")
    with _guard:
        if _state.get(name, {}).get("busy"):
            return
        _state[name] = {"busy": True, "error": None}
    threading.Thread(target=_install, args=(name, winget), name="udm-install", daemon=True).start()
