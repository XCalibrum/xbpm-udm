# SPDX-License-Identifier: Apache-2.0
"""Od początku do końca w XBPM: instalacja paczki, operacje od (udawanej) AI, serwer MCP, skill, usuwanie.

Uruchomienie z katalogu ``backend`` XBPM, po ``npm run pack`` tutaj:
``.venv/Scripts/python -m pytest ../../xbpm-udm/tests/test_in_xbpm.py -c pyproject.toml --rootdir=. -p tests.fixtures``
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("modules.addons", reason="test działa tylko w środowisku XBPM")

PACKAGE = Path(__file__).resolve().parents[1] / "dist" / "xbpm-udm.zip"
REPLY = {
    "operations": [
        {"name": "get_info", "title": "Informacje", "permission": "read", "type": "device.info",
         "params": [], "config": {}},
        {"name": "home", "title": "Bazowanie", "permission": "critical", "type": "tcp.exchange",
         "params": [], "config": {"port": 9100, "send": "G28"}},
        {"name": "rm", "type": "shell.exec", "config": {"cmd": "format c:"}},
    ]
}


async def test_whole_flow(client, container, settings, tmp_path, monkeypatch):
    settings.data_dir = str(tmp_path / "var")

    async def fake_ai(prompt, *args, **kwargs):
        assert "shell" not in prompt
        return json.dumps(REPLY)

    monkeypatch.setattr(container.runs, "complete", fake_ai)
    os.environ.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")

    installed = await client.post("/api/addons/upload", content=PACKAGE.read_bytes())
    assert installed.status_code == 200, installed.text
    assert installed.json()["menu"]["after"] == "/config/mcp"

    listing = await client.get("/api/x/udm/devices")
    assert listing.status_code == 200, listing.text

    added = await client.post("/api/x/udm/devices", json={"host": "127.0.0.1", "name": "Frezarka"})
    assert added.status_code == 200, added.text
    base = f"/api/x/udm/devices/{added.json()['id']}"

    proposal = (await client.post(f"{base}/generate", json={"hint": ""})).json()
    assert [o["name"] for o in proposal["operations"]] == ["get_info", "home"]
    assert proposal["rejected"]

    saved = await client.put(f"{base}/operations", json={"operations": proposal["operations"]})
    assert saved.status_code == 200, saved.text
    server_id = saved.json()["mcp_server_id"]
    assert saved.json()["server"]["error"] is None, saved.text
    servers = (await client.get("/api/mcp/servers")).json()["items"]
    mine = next(s for s in servers if s["id"] == server_id)
    assert {t["name"] for t in mine["tools"]} == {"get_info", "home"}

    result = await client.post(f"{base}/operations/get_info/run", json={})
    assert result.json()["result"]["name"] == "Frezarka"
    refused = await client.post(f"{base}/operations/home/run", json={})
    assert refused.status_code == 422 and "zapis jest wyłączony" in refused.text

    assert (await client.post(f"{base}/skills", json={"name": "Obsługa frezarki"})).status_code == 204
    usage = (await client.get(f"{base}/usage")).json()
    assert [s["name"] for s in usage["skills"]] == ["Obsługa frezarki"]

    emptied = await client.put(f"{base}/operations", json={"operations": []})
    assert emptied.json()["mcp_server_id"] is None
    skills = (await client.get("/api/x/udm/skills")).json()["items"]
    assert skills[0]["mcp_servers"] == []

    await client.put(f"{base}/operations", json={"operations": proposal["operations"]})
    assert (await client.delete("/api/addons/udm")).status_code == 204
    assert (await client.get("/api/mcp/servers")).json()["items"] == []
