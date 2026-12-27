# SPDX-License-Identifier: Apache-2.0
"""Od początku do końca w XBPM: instalacja paczki, operacje od (udawanej) AI, serwer MCP, skill, usuwanie.

Uruchomienie z katalogu ``backend`` XBPM, po ``npm run pack`` tutaj:
``.venv/Scripts/python -m pytest ../../xbpm-udm/tests/test_in_xbpm.py -c pyproject.toml --rootdir=. -p tests.fixtures``
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
from pathlib import Path

import pytest

pytest.importorskip("modules.addons", reason="test działa tylko w środowisku XBPM")

from modules.addons.host import Host  # noqa: E402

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

    skill = {"name": "Obsługa frezarki", "instructions": "Obsłuż frezarkę.", "mcp_servers": [server_id]}
    assert (await client.post("/api/skills", json=skill)).status_code == 201
    usage = (await client.get(f"{base}/usage")).json()
    assert [s["name"] for s in usage["skills"]] == ["Obsługa frezarki"]

    emptied = await client.put(f"{base}/operations", json={"operations": []})
    assert emptied.json()["mcp_server_id"] is None
    skills = (await client.get("/api/skills")).json()["items"]
    assert skills[0]["mcp_servers"] == []

    await client.put(f"{base}/operations", json={"operations": proposal["operations"]})
    assert (await client.delete("/api/addons/udm")).status_code == 204
    assert (await client.get("/api/mcp/servers")).json()["items"] == []


async def test_device_message_becomes_an_event(client, container, monkeypatch):
    """Nowe odczyty od AI, nasłuch na żywo, usługa z formularza platformy i zdarzenie w dzienniku XBPM."""
    if not hasattr(Host, "save_trigger"):
        pytest.skip("ten XBPM nie ma jeszcze zdarzeń z dodatków")
    server = socket.create_server(("127.0.0.1", 0))
    connections = []

    def serve():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            connections.append(conn)
            conn.sendall(b"T:20 H:1\nT:95 H:2\n")

    threading.Thread(target=serve, daemon=True).start()
    source = {"type": "tcp.lines", "config": {"port": server.getsockname()[1]}}
    found = {"name": "weight", "title": "Waga", "type": "tcp.exchange", "config": {"port": 9100, "send": "W?"}}

    async def fake_ai(prompt, *args, **kwargs):
        assert "Już znane" in prompt
        return json.dumps({"events": [found, {"name": "zly", "type": "shell.exec"}]})

    monkeypatch.setattr(container.runs, "complete", fake_ai)
    container.triggers.retry_delay = 0.05
    installed = await client.post("/api/addons/upload", content=PACKAGE.read_bytes())
    assert installed.status_code == 200 and installed.json()["triggers"]["pl"] == "Urządzenie"
    added = await client.post("/api/x/udm/devices", json={"host": "127.0.0.1", "name": "Piec"})
    ident = added.json()["id"]
    base = f"/api/x/udm/devices/{ident}"
    before = (await client.get(f"{base}/events")).json()["events"]
    assert "tcp.lines" in [e["id"] for e in before]
    discovered = (await client.post(f"{base}/events/discover")).json()
    assert discovered["added"] == 1 and discovered["rejected"]
    assert "tcp.exchange W?" in [e["command"] for e in discovered["events"]]
    options = (await client.get("/api/x/udm/device-options?q=pie")).json()
    assert [d["name"] for d in options["items"]] == ["Piec"]

    listening = await client.post(f"{base}/listen", json={"source": source})
    assert listening.status_code == 200, listening.text
    for _ in range(150):
        await asyncio.sleep(0.1)
        heard = (await client.get(f"{base}/listen/{listening.json()['id']}")).json()
        if len(heard["messages"]) == 2 or heard["error"]:
            break
    messages = [m["message"] for m in heard["messages"]]
    assert messages == [{"text": "T:20 H:1"}, {"text": "T:95 H:2"}], heard

    async def helpful_ai(prompt, *args, **kwargs):
        assert "Port zajęty" in prompt
        return "1. Zamknij inny program."

    monkeypatch.setattr(container.runs, "complete", helpful_ai)
    helped = await client.post(f"{base}/help", json={"error": "Port zajęty", "context": "nasłuch"})
    assert helped.json()["text"] == "1. Zamknij inny program."
    assert (await client.post("/api/x/udm/helpers/inny/install")).status_code == 422

    trigger = {"source": source, "template": "T:{temp} H:{hum}", "conditions": [{"field": "temp", "op": "gt", "value": 80}]}
    check = await client.post(f"{base}/triggers/check", json={"trigger": {**trigger, "name": "x", "event_name": "x"}, "messages": messages})
    assert check.json()["matches"] == [1] and check.json()["sample"]["temp"] == 95

    async def proposing_ai(prompt, *args, **kwargs):
        proposed = {**trigger, "name": "Za gorąco", "event_name": "za_goraco"}
        return json.dumps({"triggers": [proposed, {"name": "zly", "event_name": "x", "source": {"type": "shell"}}]})

    monkeypatch.setattr(container.runs, "complete", proposing_ai)
    proposal = (await client.post(f"{base}/triggers/propose")).json()
    assert [t["name"] for t in proposal["triggers"]] == ["Za gorąco"] and proposal["rejected"]
    added_preset = (await client.post(f"{base}/presets", json={"trigger": proposal["triggers"][0]})).json()
    assert [p["trigger"]["name"] for p in (await client.get(f"{base}/events")).json()["presets"]] == ["Za gorąco"]
    removed = await client.delete(f"{base}/presets/{added_preset['presets'][0]['id']}")
    assert removed.json()["presets"] == []

    body = {"name": "Za gorąco", "event_name": "za_goraco", "device_id": ident, "trigger": trigger, "sample": check.json()["sample"]}
    saved = await client.post("/api/x/udm/trigger-services", json=body)
    assert saved.status_code == 200, saved.text
    service = f"/api/trigger-services/{saved.json()['id']}"
    await container.triggers.reconcile_consumers()
    for _ in range(100):  # podgląd nadal słucha: wyzwalacz korzysta z tego samego połączenia
        await asyncio.sleep(0.1)
        if (await client.get(service)).json()["listener"]["state"] == "connected":
            break
    assert len(connections) == 1
    connections[0].sendall(b"T:30 H:9\nT:95 H:2\n")
    for _ in range(100):
        await asyncio.sleep(0.1)
        events = (await client.get(f"{service}/events")).json()["items"]
        if events and events[0]["status"] != "pending":
            break
    assert [(e["payload"]["temp"], e["payload"]["device"], e["method"]) for e in events] == [(95, "Piec", "UDM")]
    assert (await client.get(service)).json()["listener"]["state"] == "connected"
    sample = (await client.get("/api/trigger-services/event-sample?event=za_goraco")).json()["payload"]
    assert sample["hum"] == 2

    item = f"/api/x/udm/trigger-services/{saved.json()['id']}"
    assert (await client.get(item)).json()["device_id"] == ident
    assert (await client.put(item, json={**body, "event_name": "piec"})).status_code == 200
    assert (await client.get(service)).json()["event_name"] == "piec"
    assert [i["name"] for i in (await client.get(f"{base}/triggers")).json()["items"]] == ["Za gorąco"]

    assert (await client.delete("/api/addons/udm")).status_code == 204
    left = (await client.get(service)).json()
    assert left["listener"]["state"] == "stopped"  # dziennik zdarzeń zostaje
    await container.triggers.reconcile_consumers()
    server.close()
    for conn in connections:
        conn.close()
