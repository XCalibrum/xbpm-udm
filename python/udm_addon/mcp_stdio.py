# SPDX-License-Identifier: Apache-2.0
"""Serwer MCP (stdio) jednego urządzenia: ``python mcp_stdio.py <specs/id.json>``.

Opis urządzenia czytany jest przy każdym żądaniu, więc nowe operacje i cofnięta zgoda na zapis
działają od razu. Wystarcza protokół ``initialize``, ``ping``, ``tools/list``, ``tools/call``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    _ADDON = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(_ADDON / "python")]
    sys.path.append(str(_ADDON / "site"))

from udm_addon import executors, operations

VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LEVELS = {"read": "odczyt", "control": "sterowanie", "critical": "operacja krytyczna"}


def tools(device: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "name": op["name"],
            "description": f"{op['description'] or op['title']} (urządzenie: {device['name']}, "
            f"{LEVELS[op['permission']]})",
            "inputSchema": operations.input_schema(op),
            "annotations": {
                "title": op["title"],
                "readOnlyHint": op["permission"] == "read",
                "destructiveHint": op["permission"] == "critical",
            },
        }
        for op in device.get("operations") or []
    ]


def call(device: dict[str, Any], name: str, arguments: Any) -> dict[str, Any]:
    op = next((o for o in device.get("operations") or [] if o["name"] == name), None)
    try:
        if op is None:
            raise operations.Invalid(f"Nieznane narzędzie: {name}.")
        value = executors.run(device, op, arguments or {})
        picture = value.pop("_image", None) if isinstance(value, dict) else None
        text, failed = json.dumps(value, ensure_ascii=False, default=str), False
    except (operations.Invalid, executors.DeviceError, ImportError, ValueError) as exc:
        picture, text, failed = None, str(exc), True
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    if picture:
        content.append({"type": "image", "mimeType": picture[0], "data": picture[1]})
    return {"content": content, "isError": failed}


def handle(spec: Path, message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict) or "id" not in message:
        return None
    method, params = message.get("method"), message.get("params") or {}
    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
    if method == "initialize":
        asked = params.get("protocolVersion")
        reply["result"] = {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "udm", "version": "0.1.0"},
        }
    elif method == "ping":
        reply["result"] = {}
    elif method in ("tools/list", "tools/call"):
        try:
            device = json.loads(spec.read_text(encoding="utf-8"))
            device["_dir"] = str(spec.parent)
        except (OSError, ValueError):
            reply["error"] = {"code": -32603, "message": "Urządzenie usunięto z UDM."}
            return reply
        if method == "tools/list":
            reply["result"] = {"tools": tools(device)}
        else:
            reply["result"] = call(device, str(params.get("name")), params.get("arguments"))
    else:
        reply["error"] = {"code": -32601, "message": f"Nieobsługiwana metoda: {method}."}
    return reply


def main() -> None:
    spec = Path(sys.argv[1])
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        reply = handle(spec, message)
        if reply is not None:
            sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
