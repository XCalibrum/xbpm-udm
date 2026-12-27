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


async def test_arm_simulator_without_ai(client, container, monkeypatch):
    """Droga właściciela: symulator, Generuj operacje (bez AI), zapis, kalibracja i przeniesienie klocka przez MCP."""

    async def no_ai(*args, **kwargs):
        raise AssertionError("gotowe operacje nie pytają AI")

    monkeypatch.setattr(container.runs, "complete", no_ai)
    assert (await client.post("/api/addons/upload", content=PACKAGE.read_bytes())).status_code == 200
    await client.get("/api/x/udm/devices")  # ładuje moduły dodatku
    from udm_addon import store

    # symulator istnieje tylko dla testów, w interfejsie nie da się go dodać
    ident = "sim1"
    store.Store(Path(container.settings.data_dir) / "addons-data" / "udm").put(
        {"id": ident, "key": "sim:arm", "kind": "sim", "name": "Symulator", "address": "sim", "info": {},
         "arm": {"driver": "acebott"}, "allow_writes": False, "allow_keys": False, "operations": [], "events": [],
         "presets": [], "mcp_server_id": None}
    )
    base = f"/api/x/udm/devices/{ident}"
    proposal = (await client.post(f"{base}/generate", json={"hint": "", "lang": "pl"})).json()
    assert proposal["builtin"] == "arm" and not proposal["rejected"], proposal
    names = {o["name"] for o in proposal["operations"]}
    assert {"take_photo", "find_objects", "move_object", "pick_at", "place_at", "stop"} <= names

    saved = await client.put(f"{base}/operations", json={"operations": proposal["operations"]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["server"]["error"] is None
    servers = (await client.get("/api/mcp/servers")).json()["items"]
    mine = next(s for s in servers if s["id"] == saved.json()["mcp_server_id"])
    assert {t["name"] for t in mine["tools"]} == names

    status = (await client.get(f"{base}/arm")).json()
    assert status["role"] == "arm" and status["camera"]["id"] == "sim" and status["calibration"] is None
    refused = await client.post(f"{base}/operations/home/run", json={})
    assert refused.status_code == 422 and "zapis" in refused.text
    assert (await client.patch(base, json={"allow_writes": True})).status_code == 200

    from udm_addon import sim  # dodatek jest już załadowany z paczki

    plan = (await client.get(f"{base}/calibration")).json()["points"]
    clicked = []
    for point in plan:
        moved = await client.post(f"{base}/calibration/move", json=point)
        assert moved.status_code == 204, moved.text
        assert (await client.post(f"{base}/photo")).json()["image"].startswith("data:image/png;base64,")
        u, v = sim.project((point["x"], point["y"], 25.0))
        clicked.append({**point, "u": u / sim.WIDTH, "v": v / sim.HEIGHT})
    done = await client.put(f"{base}/calibration", json={"points": clicked})
    assert done.status_code == 200 and done.json()["calibration"]["max_error"] < 2, done.text

    moved = await client.post(f"{base}/operations/move_object/run", json={"arguments": {"color": "red", "x": 130, "y": -5}})
    assert moved.status_code == 200 and moved.json()["result"]["verified"], moved.text
    assert (await client.delete("/api/addons/udm")).status_code == 204


async def test_network_arm_and_usb_camera(client, container, monkeypatch):
    """Płytka po HTTP (udawana na porcie 8080) i kamera USB (udawana): oba zestawy bez AI i przypięcie kamery."""

    async def no_ai(*args, **kwargs):
        raise AssertionError("gotowe operacje nie pytają AI")

    monkeypatch.setattr(container.runs, "complete", no_ai)
    assert (await client.post("/api/addons/upload", content=PACKAGE.read_bytes())).status_code == 200
    await client.get("/api/x/udm/devices")  # ładuje moduły dodatku

    from udm_addon import discovery, sim

    camera = {"key": "usb:kamera", "kind": "usb", "name": "Kamera testowa", "address": "USB\\KAMERA",
              "info": {"device_class": "Camera"}, "online": True}
    monkeypatch.setattr(discovery, "local_devices", lambda refresh=False: [camera])
    try:
        server = sim.http_server(sim.Board(sim.Sim(instant=True)), 8080)
    except OSError:
        pytest.skip("port 8080 jest zajęty")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        added = await client.post("/api/x/udm/devices", json={"host": "127.0.0.1", "name": "Ramię"})
        arm_id = added.json()["id"]
        arm_base = f"/api/x/udm/devices/{arm_id}"
        proposal = (await client.post(f"{arm_base}/generate", json={})).json()
        assert proposal["builtin"] == "arm", proposal
        assert (await client.put(f"{arm_base}/operations", json={"operations": proposal["operations"]})).status_code == 200
        assert (await client.get(f"{arm_base}/arm")).json()["driver"] == "acebott"

        items = (await client.get("/api/x/udm/devices")).json()["items"]
        cam_id = next(d["id"] for d in items if d["name"] == "Kamera testowa")
        cam_base = f"/api/x/udm/devices/{cam_id}"
        offered = (await client.post(f"{cam_base}/generate", json={})).json()
        names = {o["name"] for o in offered["operations"]}
        assert offered["builtin"] == "camera" and {"take_photo", "find_objects", "move_object"} <= names, offered
        saved = await client.put(f"{cam_base}/operations", json={"operations": offered["operations"]})
        assert saved.status_code == 200 and saved.json()["server"]["error"] is None, saved.text

        status = (await client.get(f"{cam_base}/arm")).json()
        assert status["arm"]["id"] == arm_id and status["arm"]["calibrated"] is False, status
        assert (await client.get(f"{arm_base}/arm")).json()["camera"]["id"] == cam_id
        found = await client.get(f"/api/x/udm/cameras?arm_id={arm_id}")
        assert [d["id"] for d in found.json()["items"]] == [cam_id]

        refused = await client.post(f"{cam_base}/operations/home/run", json={})
        assert refused.status_code == 422 and "zapis" in refused.text
        await client.patch(arm_base, json={"allow_writes": True})
        assert (await client.post(f"{cam_base}/operations/home/run", json={})).status_code == 200
        chosen = await client.put(f"{arm_base}/camera", json={"camera_id": None})
        assert chosen.json()["camera"] is None
        assert (await client.get(f"{cam_base}/arm")).json()["arm"]["id"] == arm_id  # nadal wolne ramię
        changed = await client.put(f"{arm_base}/arm-settings", json={"settings": {"fore": 500}})
        assert changed.status_code == 422
        assert (await client.delete("/api/addons/udm")).status_code == 204
    finally:
        server.shutdown()
        server.server_close()
