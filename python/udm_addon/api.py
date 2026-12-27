# SPDX-License-Identifier: Apache-2.0
"""API dodatku. Wszystko tylko dla administratora (``host.admin``).

Korzystają z urządzeń agenci: administrator dodaje serwer MCP urządzenia do wybranych skilli.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import DomainError, NotFound
from udm_addon import arm, discovery, events, executors, generator, helpers, operations, profiles, robot, vision
from udm_addon.hub import Hub, Previews
from udm_addon.store import Store, device_id

SERVER_SCRIPT = Path(__file__).resolve().parent / "mcp_stdio.py"


class NewDevice(BaseModel):
    host: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=80)


class Change(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    allow_writes: bool | None = None
    allow_keys: bool | None = None


class Scan(BaseModel):
    cidr: str = Field(max_length=40)


class Generate(BaseModel):
    hint: str = Field(default="", max_length=4000)
    lang: str = Field(default="pl", max_length=5)


class Simulator(BaseModel):
    lang: str = Field(default="pl", max_length=5)


class CameraChoice(BaseModel):
    #: identyfikator kamery, ``sim`` = kamera symulatora, ``None`` = bez kamery
    camera_id: str | None = Field(default=None, max_length=64)
    scheme: str = Field(default="rtsp", pattern="^(rtsp|http)$")
    port: int = Field(default=554, ge=1, le=65535)
    path: str = Field(default="/", max_length=500)


class ArmSettings(BaseModel):
    settings: dict[str, float]
    port: int | None = Field(default=None, ge=1, le=65535)


class Point(BaseModel):
    x: float = Field(ge=-300, le=300)
    y: float = Field(ge=-300, le=300)


class Clicked(Point):
    #: miejsce końcówki chwytaka na zdjęciu, w ułamkach szerokości i wysokości
    u: float = Field(ge=0, le=1)
    v: float = Field(ge=0, le=1)


class Calibration(BaseModel):
    points: list[Clicked] = Field(min_length=4, max_length=20)


class Operations(BaseModel):
    operations: list[dict[str, Any]] = Field(max_length=operations.MAX_OPERATIONS)


class Run(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)


class Listen(BaseModel):
    source: dict[str, Any]


class Preset(BaseModel):
    trigger: dict[str, Any]


class Check(BaseModel):
    trigger: dict[str, Any]
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=Previews.LIMIT)


class SaveTrigger(BaseModel):
    """Formularz usługi wyzwalającej XBPM: nazwę i zdarzenie daje platforma, resztę dodatek."""

    name: str = Field(min_length=1, max_length=120)
    event_name: str = Field(min_length=1, max_length=120)
    device_id: str = Field(min_length=1, max_length=64)
    trigger: dict[str, Any]
    #: ładunek, z którego projektuje się start procesu
    sample: dict[str, Any] | None = None


class Help(BaseModel):
    error: str = Field(min_length=1, max_length=2000)
    #: co robił administrator, np. nazwa źródła albo operacji
    context: str = Field(default="", max_length=300)


class Model(BaseModel):
    runtime: str = Field(default="", max_length=40)
    model: str = Field(default="", max_length=200)


def _bad(message: str) -> DomainError:
    return DomainError("udm.invalid", message, status_code=422)


def server_name(device: dict[str, Any]) -> str:
    return f"UDM {device['name']} [{device['id'][:4]}]"


def is_camera(device: dict[str, Any]) -> bool:
    info = device.get("info") or {}
    if device["kind"] == "usb":
        return info.get("device_class") in events.CAMERA_CLASSES
    return device["kind"] == "network" and 554 in (info.get("ports") or [])


def is_arm(device: dict[str, Any]) -> bool:
    return device["kind"] == "sim" or device.get("arm") is not None


ADVICE = {
    "arm": {
        "pl": "Rozpoznano ramię, operacje są gotowe bez udziału AI. Potem włącz zezwolenie na zapis, a w sekcji "
        "Kamera i kalibracja wybierz kamerę i kliknij Kalibruj.",
        "en": "The arm was recognised, the operations are ready without AI. Then enable writing and, in Camera and "
        "calibration, choose the camera and click Calibrate.",
    },
    "camera": {
        "pl": "Kamera: operacje są gotowe bez udziału AI.",
        "en": "Camera: the operations are ready without AI.",
    },
    "camera_alone": {
        "pl": "Kamera: zdjęcie i szukanie obiektów są gotowe. Podnoszenie i przenoszenie pojawi się, gdy dodasz "
        "ramię (albo symulator) i przegenerujesz.",
        "en": "Camera: photo and object search are ready. Picking and moving appear once you add an arm (or the "
        "simulator) and generate again.",
    },
    "ch340": {
        "pl": "Ta płytka (CH340) nie odpowiada po USB. Ramię ACEBOTT z firmware producenta przyjmuje komendy tylko "
        "przez Wi-Fi: dodaj urządzenie sieciowe o adresie 192.168.4.1 i tam wygeneruj operacje.",
        "en": "This board (CH340) does not answer over USB. The ACEBOTT arm with the vendor firmware takes commands "
        "over Wi-Fi only: add a network device at 192.168.4.1 and generate operations there.",
    },
}


def create_router(host: Any) -> APIRouter:
    router = APIRouter(tags=["udm"])
    store = Store(host.data_dir)
    #: znalezione skanem sieci, jeszcze niezapisane
    scanned: dict[str, dict[str, Any]] = {}
    hub = Hub(host.data_dir)
    previews = Previews(hub)
    #: starszy XBPM nie zna zdarzeń z dodatków: reszta UDM działa jak dotąd
    can_trigger = hasattr(host, "save_trigger")
    admin = Depends(host.admin)
    session = Depends(host.db_session)

    def known(found: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": device_id(found["key"]),
            **{k: found[k] for k in ("key", "kind", "name", "address", "info")},
            "allow_writes": False,
            "allow_keys": False,
            "operations": [],
            "events": [],
            "presets": [],
            "mcp_server_id": None,
        }

    async def everything(refresh: bool = False) -> dict[str, dict[str, Any]]:
        """Zapisane i właśnie widoczne urządzenia, każde ze stanem ``online``."""
        found = await asyncio.to_thread(discovery.local_devices, refresh)
        saved = store.devices()
        live = {device_id(f["key"]): f for f in [*scanned.values(), *found]}
        out: dict[str, dict[str, Any]] = {}
        for ident, f in live.items():
            out[ident] = {**known(f), "online": f.get("online", True), "saved": False}
        for ident, device in saved.items():
            current = live.get(ident)
            if device["kind"] == "sim":
                online = True
            elif device["kind"] == "network":
                ports = await asyncio.to_thread(_reachable, device)
                online = bool(ports)
            else:
                online = bool(current and current.get("online", True))
            address = current["address"] if current else device["address"]
            out[ident] = {**device, "address": address, "online": online, "saved": True}
        return out

    def _reachable(device: dict[str, Any]) -> list[int]:
        try:
            address = discovery.resolve_private(device["address"])
        except ValueError:
            return []
        ports = device["info"].get("ports") or list(discovery.NETWORK_PORTS)
        return [p for p in ports if discovery.port_open(address, p)]

    async def find(ident: str) -> dict[str, Any]:
        device = store.get(ident) or (await everything()).get(ident)
        if device is None:
            raise NotFound("urządzenie", ident)
        return {k: v for k, v in device.items() if k not in ("online", "saved")}

    async def publish(s: Any, actor: Any, device: dict[str, Any]) -> None:
        """Zapisuje urządzenie i jego serwer MCP (brak operacji = brak serwera)."""
        if not device["operations"]:
            if device["mcp_server_id"]:
                await host.delete_mcp_server(s, actor, device["mcp_server_id"])
                device["mcp_server_id"] = None
            store.write_spec(device)
        else:
            spec = store.write_spec(device)
            device["mcp_server_id"] = await host.save_mcp_server(
                s,
                actor,
                server_id=device["mcp_server_id"],
                name=server_name(device),
                args=[str(SERVER_SCRIPT), str(spec)],
            )
        await s.commit()
        store.put(device)

    async def ask(p: Any, prompt: str, system: str) -> str:
        choice = store.settings()
        reply = await host.ask_ai(
            prompt, system=system, runtime=choice["runtime"], model=choice["model"], owner_id=p.user_id
        )
        if not reply:
            raise DomainError(
                "udm.no_answer",
                "AI nie odpowiedziała. Sprawdź model w Ustawieniach, zakładka Dodatki.",
                status_code=502,
            )
        return str(reply)

    async def propose_with(p: Any, prompt: str, system: str, key: str) -> tuple[list[Any], str]:
        """Lista propozycji i ewentualna rada AI, czego brakuje do pełnej obsługi."""
        reply = await ask(p, prompt, system + generator.ADVICE)
        try:
            return generator.parse(reply, key), generator.advice(reply, key)
        except ValueError as exc:
            raise _bad(str(exc)) from None

    async def view(s: Any, device: dict[str, Any], online: bool) -> dict[str, Any]:
        server = None
        if device["mcp_server_id"]:
            server = await host.mcp_server(s, device["mcp_server_id"])
        return {**device, "online": online, "server": server,
                "types": list(operations.types_for(device["kind"]))}

    async def one(s: Any, ident: str) -> dict[str, Any]:
        found = (await everything()).get(ident)
        if found is None:
            raise NotFound("urządzenie", ident)
        device = {k: v for k, v in found.items() if k not in ("online", "saved")}
        return await view(s, device, found["online"])

    @router.get("/devices")
    async def devices(refresh: bool = False, _: Any = admin) -> dict[str, Any]:
        items = [
            {**{k: d[k] for k in ("id", "kind", "name", "address", "online", "saved")},
             "operations": len(d["operations"])}
            for d in (await everything(refresh)).values()
        ]
        items.sort(key=lambda d: (not d["saved"], not d["online"], d["name"].lower()))
        return {"items": items}

    @router.post("/devices")
    async def add(body: NewDevice, _: Any = admin, s: Any = session) -> dict[str, Any]:
        try:
            ports = await asyncio.to_thread(discovery.probe, body.host)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        device = known(discovery.network_device(body.host, ports, body.name.strip()))
        if store.get(device["id"]) is None:
            store.put(device)
        return await one(s, device["id"])

    @router.post("/scan")
    async def scan(body: Scan, _: Any = admin) -> dict[str, Any]:
        try:
            found = await asyncio.to_thread(discovery.scan, body.cidr)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        scanned.update({f["key"]: f for f in found})
        return {"found": len(found)}

    @router.get("/devices/{ident}")
    async def detail(ident: str, _: Any = admin, s: Any = session) -> dict[str, Any]:
        return await one(s, ident)

    @router.patch("/devices/{ident}")
    async def change(ident: str, body: Change, p: Any = admin, s: Any = session) -> dict[str, Any]:
        device = await find(ident)
        if body.name is not None:
            device["name"] = body.name.strip()
        if body.allow_writes is not None:
            device["allow_writes"] = body.allow_writes
        if body.allow_keys is not None:
            device["allow_keys"] = body.allow_keys
            if not body.allow_keys:
                previews.stop_device(ident)
        await publish(s, p, device)
        return await one(s, ident)

    @router.delete("/devices/{ident}", status_code=204)
    async def forget(ident: str, p: Any = admin, s: Any = session) -> None:
        device = await find(ident)
        previews.stop_device(ident)
        for item in await triggers_of(s, ident):
            await host.delete_trigger(s, item["id"])
        if device["mcp_server_id"]:
            await host.delete_mcp_server(s, p, device["mcp_server_id"])
        await s.commit()
        store.delete(ident)
        scanned.pop(device["key"], None)

    @router.post("/devices/{ident}/generate")
    async def generate(ident: str, body: Generate, p: Any = admin) -> dict[str, Any]:
        """Propozycja od AI. Nic nie zapisuje: administrator wybiera, co udostępnić."""
        device = await find(ident)
        ready = await builtin(device, "en" if body.lang == "en" else "pl")
        if ready is not None and ready["operations"]:
            return ready
        prompt = generator.build_prompt(device, body.hint)
        proposed, advice = await propose_with(p, prompt, generator.SYSTEM, "operations")
        good, problems = operations.validate_all(proposed, device["kind"])
        return {"operations": good, "rejected": problems, "advice": ready["advice"] if ready else advice}

    @router.put("/devices/{ident}/operations")
    async def save(ident: str, body: Operations, p: Any = admin, s: Any = session) -> dict[str, Any]:
        device = await find(ident)
        good, problems = operations.validate_all(body.operations, device["kind"])
        if problems:
            raise _bad("; ".join(problems[:5]))
        device["operations"] = good
        if is_camera(device) and not is_arm(device) and any(o["type"] in profiles.TYPES for o in good):
            link_camera(device)
        await publish(s, p, device)
        return await one(s, ident)

    @router.post("/devices/{ident}/operations/{name}/run")
    async def try_out(ident: str, name: str, body: Run, _: Any = admin) -> dict[str, Any]:
        device = await find(ident)
        op = next((o for o in device["operations"] if o["name"] == name), None)
        if op is None:
            raise NotFound("operacja", name)
        try:
            result = await asyncio.to_thread(executors.run, store.runtime(device), op, body.arguments)
        except (operations.Invalid, executors.DeviceError, ImportError, ValueError) as exc:
            raise _bad(str(exc)) from None
        return {"result": result}

    @router.get("/devices/{ident}/usage")
    async def usage(ident: str, p: Any = admin, s: Any = session) -> dict[str, Any]:
        device = await find(ident)
        if not device["mcp_server_id"]:
            return {"skills": [], "agents": []}
        return await host.mcp_server_usage(s, p, device["mcp_server_id"])

    @router.get("/settings")
    async def settings(_: Any = admin) -> dict[str, str]:
        return store.settings()

    @router.put("/settings")
    async def save_settings(body: Model, _: Any = admin) -> dict[str, str]:
        store.save_settings(body.runtime, body.model)
        return store.settings()

    @router.post("/devices/{ident}/help")
    async def explain(ident: str, body: Help, p: Any = admin) -> dict[str, str]:
        """AI wyjaśnia błąd i podaje kroki. Nic nie wykonuje."""
        prompt = generator.build_help_prompt(await find(ident), body.error, body.context)
        return {"text": (await ask(p, prompt, generator.HELP_SYSTEM)).strip()[:6000]}

    @router.post("/helpers/{name}/install", status_code=202)
    async def install_helper(name: str, _: Any = admin) -> dict[str, bool]:
        try:
            helpers.install(name)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        return {"started": True}

    # ---------------------------------------------------------------- wyzwalacze

    async def triggers_of(s: Any, ident: str | None = None) -> list[dict[str, Any]]:
        if not can_trigger:
            return []
        items = await host.triggers(s)
        return [i for i in items if ident is None or i["config"]["source"].get("device_id") == ident]

    def need_consent(device: dict[str, Any], source: dict[str, Any]) -> None:
        if source["type"] in events.KEYBOARD_SOURCES and not device.get("allow_keys"):
            raise executors.DeviceError(
                "Nasłuch klawiatury jest wyłączony. Administrator włącza go w UDM na stronie urządzenia."
            )

    async def trigger_stream(source: dict[str, Any]) -> AsyncGenerator[dict[str, Any] | None, None]:
        """Źródło zdarzeń dla usługi wyzwalającej XBPM (działa w tle, bez zalogowanego użytkownika)."""
        ident = str(source.get("device_id"))

        def current() -> dict[str, Any]:
            device = store.get(ident)
            if device is None:
                raise executors.DeviceError("Urządzenie usunięto z UDM.")
            need_consent(device, source["trigger"]["source"])
            return device

        device = current()
        trigger = events.validate(source["trigger"], device)
        gate = events.Gate(trigger, device["name"])
        async with aclosing(hub.listen(device, trigger["source"])) as messages:
            async for message in messages:
                if message is None:
                    yield None
                    continue
                if trigger["source"]["type"] in events.KEYBOARD_SOURCES:
                    current()  # cofnięta zgoda działa od razu
                if (payload := gate.accept(message)) is not None:
                    yield payload

    def checked(raw: dict[str, Any], device: dict[str, Any]) -> dict[str, Any]:
        try:
            return events.validate(raw, device)
        except operations.Invalid as exc:
            raise _bad(str(exc)) from None

    @router.get("/device-options")
    async def options(q: str = "", limit: int = 20, offset: int = 0, _: Any = admin) -> dict[str, Any]:
        """Wybór urządzenia w formularzu usługi wyzwalającej."""
        found = [
            d for d in (await everything()).values() if q.lower() in f"{d['name']} {d['address']}".lower()
        ]
        found.sort(key=lambda d: (not d["saved"], not d["online"], d["name"].lower()))
        offset, limit = max(offset, 0), min(max(limit, 1), 200)
        items = [{k: d[k] for k in ("id", "name", "kind", "address", "online")} for d in found]
        return {"items": items[offset : offset + limit], "total": len(items)}

    async def listed(device: dict[str, Any]) -> list[dict[str, Any]]:
        return await asyncio.to_thread(events.listenable, device)

    @router.get("/devices/{ident}/events")
    async def listenable(ident: str, _: Any = admin) -> dict[str, Any]:
        device = await find(ident)
        return {"available": can_trigger, "events": await listed(device), "presets": events.presets(device)}

    @router.post("/devices/{ident}/events/discover")
    async def discover(ident: str, p: Any = admin) -> dict[str, Any]:
        """AI szuka dalszych odczytów do śledzenia. Zapisane czekają, aż administrator założy na nich usługę."""
        device = await find(ident)
        before = {e["id"] for e in await listed(device)}
        known_now = [events.command_of(o) for o in events.reads(device)]
        prompt = generator.build_events_prompt(device, known_now)
        proposed, advice = await propose_with(p, prompt, generator.EVENTS_SYSTEM, "events")
        good, problems = [], []
        for raw in proposed[: events.MAX_TRIGGERS]:
            try:
                op = operations.validate({**raw, "params": [], "permission": "read"}, device["kind"])
                if op["type"] not in events.POLLED or op["permission"] != "read":
                    raise operations.Invalid("to nie jest odczyt")
            except (operations.Invalid, TypeError, AttributeError) as exc:
                label = raw.get("name", "?") if isinstance(raw, dict) else "?"
                problems.append(f"{label}: {exc}")
                continue
            if events.request_id(op) not in before and all(events.request_id(o) != events.request_id(op) for o in good):
                good.append(op)
        if good:
            fresh = await find(ident)  # odpowiedź AI trwa, urządzenie mogło się w tym czasie zmienić
            fresh["events"] = [*(fresh.get("events") or []), *good][-events.MAX_TRIGGERS :]
            store.put(fresh)
            device = fresh
        return {"events": await listed(device), "added": len(good), "rejected": problems, "advice": advice}

    @router.get("/devices/{ident}/triggers")
    async def triggers(ident: str, _: Any = admin, s: Any = session) -> dict[str, Any]:
        """Usługi wyzwalające urządzenia (znikną razem z nim)."""
        return {"items": [{"id": i["id"], "name": i["name"]} for i in await triggers_of(s, ident)]}

    @router.post("/devices/{ident}/listen")
    async def listen(ident: str, body: Listen, _: Any = admin) -> dict[str, str]:
        device = await find(ident)
        try:
            source = events.source(body.source, device)
            need_consent(device, source)
        except (operations.Invalid, executors.DeviceError) as exc:
            raise _bad(str(exc)) from None
        previews.stop_device(ident)
        return {"id": previews.start(device, source)}

    @router.get("/devices/{ident}/listen/{listen_id}")
    async def heard(ident: str, listen_id: str, after: int = 0, _: Any = admin) -> dict[str, Any]:
        found = previews.read(listen_id, ident, after)
        if found is None:
            raise NotFound("nasłuch", listen_id)
        return found

    @router.delete("/devices/{ident}/listen/{listen_id}", status_code=204)
    async def stop_listening(ident: str, listen_id: str, _: Any = admin) -> None:
        previews.stop(listen_id, ident)

    @router.post("/devices/{ident}/triggers/check")
    async def check(ident: str, body: Check, _: Any = admin) -> dict[str, Any]:
        """Które z odebranych komunikatów uruchomią wyzwalacz i co dostanie proces."""
        device = await find(ident)
        trigger = checked(body.trigger, device)
        return {"trigger": trigger, **events.try_out(trigger, body.messages, device["name"])}

    def proposal(raw: Any, device: dict[str, Any]) -> dict[str, Any]:
        """Sprawdzona propozycja. Śledzić można tylko odczyt, który jest już na liście urządzenia."""
        trigger = events.validate(raw, device)
        request = trigger["source"]["config"].get("request")
        if request and events.request_id(request) not in {events.request_id(o) for o in events.reads(device)}:
            raise operations.Invalid("odczyt spoza listy, najpierw użyj „Sprawdź, czy są inne”")
        return trigger

    @router.post("/devices/{ident}/triggers/propose")
    async def propose(ident: str, p: Any = admin) -> dict[str, Any]:
        """Propozycja od AI. Nic nie zapisuje: administrator dodaje wybrane."""
        device = await find(ident)
        prompt = generator.build_trigger_prompt(device)
        proposed, advice = await propose_with(p, prompt, generator.TRIGGERS_SYSTEM, "triggers")
        good, problems = [], []
        for raw in proposed[: events.MAX_TRIGGERS]:
            try:
                good.append(proposal(raw, device))
            except (operations.Invalid, TypeError, AttributeError) as exc:
                label = raw.get("name", "?") if isinstance(raw, dict) else "?"
                problems.append(f"{label}: {exc}")
        return {"triggers": good, "rejected": problems, "advice": advice}

    @router.post("/devices/{ident}/presets")
    async def add_preset(ident: str, body: Preset, _: Any = admin) -> dict[str, Any]:
        device = await find(ident)
        try:
            trigger = proposal(body.trigger, device)
        except operations.Invalid as exc:
            raise _bad(str(exc)) from None
        others = [t for t in device.get("presets") or [] if events.preset_id(t) != events.preset_id(trigger)]
        device["presets"] = [*others, trigger][-events.MAX_TRIGGERS :]
        store.put(device)
        return {"presets": events.presets(device)}

    @router.delete("/devices/{ident}/presets/{preset}")
    async def remove_preset(ident: str, preset: str, _: Any = admin) -> dict[str, Any]:
        device = await find(ident)
        device["presets"] = [t for t in device.get("presets") or [] if events.preset_id(t) != preset]
        store.put(device)
        return {"presets": events.presets(device)}

    # ---------------------------------------------------------------- ramię i kamera

    def saved_arms() -> list[dict[str, Any]]:
        return [d for d in store.devices().values() if is_arm(d)]

    def arm_for(camera: dict[str, Any]) -> dict[str, Any] | None:
        """Ramię tej kamery, a gdy żadne jej nie ma: ramię bez kamery albo symulator."""
        arms = saved_arms()
        chosen = [a for a in arms if ((a.get("arm") or {}).get("camera") or {}).get("id") == camera["id"]]
        free = [a for a in arms if a["kind"] != "sim" and not (a.get("arm") or {}).get("camera")]
        return next(iter([*chosen, *free]), None)

    def camera_record(camera: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
        record = {k: camera.get(k) for k in ("id", "key", "kind", "name", "address", "info")}
        default = {"scheme": "rtsp", "port": 554, "path": "/"} if camera["kind"] == "network" else {}
        return {**record, "config": default if config is None else config}

    def assign(device: dict[str, Any], camera: dict[str, Any] | None) -> None:
        """Przypina kamerę do ramienia. Inna kamera unieważnia kalibrację."""
        data = device.setdefault("arm", {}) if device.get("arm") is None else device["arm"]
        before = (data.get("camera") or {}).get("id") or ("sim" if robot.sim_camera(device) else None)
        data["camera"] = camera
        after = (camera or {}).get("id") or ("sim" if device["kind"] == "sim" else None)
        if before != after:
            data.pop("calibration", None)
        for other in store.devices().values():
            if other.get("arm_id") == device["id"] and other["id"] != (camera or {}).get("id"):
                other["arm_id"] = None
                store.put(other)
        store.put(device)

    def link_camera(camera: dict[str, Any]) -> None:
        found = arm_for(camera)
        if found is None:
            return
        camera["arm_id"] = found["id"]
        if found["kind"] != "sim" and not (found.get("arm") or {}).get("camera"):
            assign(found, camera_record(camera))

    async def builtin(device: dict[str, Any], lang: str) -> dict[str, Any] | None:
        """Gotowe operacje dla ramienia i kamery, bez AI. ``None``: urządzenie bez gotowego zestawu."""

        def answer(types: Any, advice: str, kind: str) -> dict[str, Any]:
            raw = profiles.operations_for(types, lang)
            good, problems = operations.validate_all(raw, device["kind"])
            return {"operations": good, "rejected": problems, "advice": ADVICE[advice][lang], "builtin": kind}

        try:
            found = await asyncio.to_thread(robot.identify, device)
        except arm.DeviceError as exc:
            raise _bad(str(exc)) from None
        except ValueError:
            found = None
        if found:
            data = dict(device.get("arm") or {})
            data["driver"] = found["driver"]
            if found["port"]:
                data["port"] = found["port"]
            device["arm"] = data
            store.put(device)  # tylko rozpoznanie: sposób rozmowy z ramieniem
            return answer(tuple(profiles.TYPES), "arm", "arm")
        if is_camera(device):
            if arm_for(device):
                return answer(profiles.THROUGH_CAMERA, "camera", "camera")
            return answer(("camera.photo", "camera.find"), "camera_alone", "camera")
        if device["kind"] == "serial" and (device.get("info") or {}).get("vid") == "1a86":
            # AI i tak może coś zaproponować, ale najpierw mówimy o Wi-Fi
            return {"operations": [], "rejected": [], "advice": ADVICE["ch340"][lang]}
        return None

    @router.post("/simulator")
    async def add_simulator(body: Simulator, _: Any = admin, s: Any = session) -> dict[str, Any]:
        """Symulator ramienia jako urządzenie: nic nie trzeba uruchamiać."""
        name = "Arm simulator" if body.lang == "en" else "Symulator ramienia"
        device = known({"key": "sim:arm", "kind": "sim", "name": name, "address": "sim", "info": {}})
        if store.get(device["id"]) is None:
            device["arm"] = {"driver": "acebott"}
            store.put(device)
        return await one(s, device["id"])

    async def arm_device(ident: str) -> dict[str, Any]:
        device = await find(ident)
        if not is_arm(device):
            raise _bad("To urządzenie nie jest ramieniem. Najpierw kliknij Generuj operacje.")
        return device

    async def acting(action: Any, *args: Any) -> Any:
        try:
            return await asyncio.to_thread(action, *args)
        except (arm.DeviceError, operations.Invalid, ImportError, ValueError, OSError) as exc:
            raise _bad(str(exc)) from None

    def arm_view(device: dict[str, Any]) -> dict[str, Any]:
        data = device.get("arm") or {}
        sim = robot.sim_camera(device)
        camera = data.get("camera")
        camera_id = "sim" if sim else (camera or {}).get("id")
        calibration = robot.calibration_of(device, camera_id) if camera_id else None
        driver = robot.driver_of(device)
        values = robot.settings_of(device)
        return {
            "role": "arm",
            "driver": driver,
            "port": data.get("port"),
            "simulator": device["kind"] == "sim",
            "camera": {"id": camera_id, "name": (camera or {}).get("name"), "kind": (camera or {}).get("kind"),
                       "config": (camera or {}).get("config") or {}} if camera_id else None,
            "calibration": {k: calibration[k] for k in ("errors", "max_error")} if calibration else None,
            "settings": values,
        }

    @router.get("/devices/{ident}/arm")
    async def arm_status(ident: str, _: Any = admin) -> dict[str, Any]:
        """Dla ramienia: kamera, kalibracja i ustawienia. Dla kamery: jej ramię."""
        device = await find(ident)
        if is_arm(device):
            return arm_view(device)
        if not is_camera(device):
            return {"role": None}
        found = store.get(device["arm_id"]) if device.get("arm_id") else arm_for(device)
        if found is None:
            return {"role": "camera", "arm": None}
        calibrated = robot.calibration_of(found, device["id"]) is not None
        return {"role": "camera", "arm": {"id": found["id"], "name": found["name"], "calibrated": calibrated,
                                          "allow_writes": found["allow_writes"]}}

    @router.get("/cameras")
    async def cameras(arm_id: str = "", q: str = "", limit: int = 20, offset: int = 0, _: Any = admin) -> dict[str, Any]:
        found = [
            {"id": d["id"], "name": d["name"], "address": d["address"]}
            for d in (await everything()).values()
            if (is_camera(d) or d["kind"] == "network") and not is_arm(d) and d["id"] != arm_id
        ]
        chosen = store.get(arm_id) if arm_id else None
        if chosen and (chosen["kind"] == "sim" or chosen["address"] in ("127.0.0.1", "localhost")):
            found.insert(0, {"id": "sim", "name": "sim", "address": "sim"})
        found = [d for d in found if q.lower() in f"{d['name']} {d['address']}".lower()]
        offset, limit = max(offset, 0), min(max(limit, 1), 200)
        return {"items": found[offset : offset + limit], "total": len(found)}

    @router.put("/devices/{ident}/camera")
    async def set_camera(ident: str, body: CameraChoice, _: Any = admin) -> dict[str, Any]:
        device = await arm_device(ident)
        camera = None
        if body.camera_id == "sim":
            camera = None if device["kind"] == "sim" else {"id": "sim", "sim": True, "name": "sim"}
        elif body.camera_id:
            found = await find(body.camera_id)
            config = None
            if found["kind"] == "network":
                try:
                    config = {"scheme": body.scheme, "port": body.port, "path": operations.clean_path(body.path)}
                except operations.Invalid as exc:
                    raise _bad(str(exc)) from None
            camera = camera_record(found, config)
            assign(device, camera)
            found["arm_id"] = device["id"]
            store.put(found)
            return arm_view(device)
        assign(device, camera)
        return arm_view(device)

    @router.put("/devices/{ident}/arm-settings")
    async def set_arm(ident: str, body: ArmSettings, _: Any = admin) -> dict[str, Any]:
        device = await arm_device(ident)
        before = robot.settings_of(device)
        for name, value in body.settings.items():
            low, high = robot.SETTING_LIMITS.get(name, (None, None))
            if low is None or not low <= value <= high:
                raise _bad(f"{name}: dozwolone od {low} do {high}." if low is not None else f"Nieznane: {name}.")
        data = dict(device.get("arm") or {})
        data["settings"] = {**(data.get("settings") or {}), **body.settings}
        if body.port:
            data["port"] = body.port
        # zmiana wymiarów albo wysokości klocka przesuwa to, co zmierzyła kalibracja
        if any(before.get(k) != v for k, v in body.settings.items() if k in ("block_h", "base_h", "upper", "fore", "base_center")):
            data.pop("calibration", None)
        device["arm"] = data
        store.put(device)
        return arm_view(device)

    @router.post("/devices/{ident}/photo")
    async def photo(ident: str, _: Any = admin) -> dict[str, Any]:
        device = store.runtime(await find(ident))

        def take() -> dict[str, Any]:
            if is_arm(device):
                return robot.image(robot.snapshot(device))
            return robot.image(vision.capture({**device, "config": {}}))

        shot = await acting(take)
        mime, data = shot.pop("_image")
        return {**shot, "image": f"data:{mime};base64,{data}"}

    @router.get("/devices/{ident}/calibration")
    async def calibration_plan(ident: str, _: Any = admin) -> dict[str, Any]:
        device = store.runtime(await arm_device(ident))
        await acting(robot.camera_of, device)
        return {"points": await acting(robot.calibration_points, device)}

    @router.post("/devices/{ident}/calibration/move", status_code=204)
    async def calibration_move(ident: str, body: Point, _: Any = admin) -> None:
        await acting(robot.show_point, store.runtime(await arm_device(ident)), body.x, body.y)

    @router.put("/devices/{ident}/calibration")
    async def save_calibration(ident: str, body: Calibration, _: Any = admin) -> dict[str, Any]:
        device = await arm_device(ident)
        result = await acting(robot.calibrate, device, [p.model_dump() for p in body.points])
        device["arm"] = {**(device.get("arm") or {}), "calibration": result}
        store.put(device)
        return arm_view(device)

    @router.delete("/devices/{ident}/calibration", status_code=204)
    async def drop_calibration(ident: str, _: Any = admin) -> None:
        device = await arm_device(ident)
        (device.get("arm") or {}).pop("calibration", None)
        store.put(device)

    @router.post("/devices/{ident}/arm-stop", status_code=204)
    async def arm_stop(ident: str, _: Any = admin) -> None:
        await acting(robot.stop, store.runtime(await arm_device(ident)))

    @router.post("/devices/{ident}/sim-reset", status_code=204)
    async def sim_reset(ident: str, _: Any = admin) -> None:
        device = await arm_device(ident)
        if device["kind"] != "sim":
            raise _bad("To nie jest symulator.")
        for suffix in ("world.json", "pose.json"):
            (store.spec_path(ident).parent / f"{ident}.{suffix}").unlink(missing_ok=True)

    async def write_trigger(s: Any, p: Any, body: SaveTrigger, trigger_id: str | None) -> dict[str, str]:
        if not can_trigger:
            raise _bad("Wyzwalacze z urządzeń wymagają nowszej wersji XBPM.")
        ident = body.device_id
        device = await find(ident)
        trigger = checked({**body.trigger, "name": body.name, "event_name": body.event_name}, device)
        try:
            need_consent(device, trigger["source"])
        except executors.DeviceError as exc:
            raise _bad(str(exc)) from None
        mine = await triggers_of(s, ident)
        if trigger_id is not None and trigger_id not in {i["id"] for i in await triggers_of(s)}:
            raise NotFound("wyzwalacz", trigger_id)
        if trigger_id not in {i["id"] for i in mine} and len(mine) >= events.MAX_TRIGGERS:
            raise _bad(f"Urządzenie może mieć do {events.MAX_TRIGGERS} wyzwalaczy.")
        if store.get(ident) is None:
            store.put(device)  # nasłuch w tle czyta urządzenie z danych dodatku
        saved = await host.save_trigger(
            s,
            p,
            trigger_id=trigger_id,
            name=trigger["name"],
            event_name=trigger["event_name"],
            source={"device_id": ident, "trigger": trigger},
            label=device["name"],
            path=ident,
            sample=body.sample,
        )
        await s.commit()
        return {"id": saved}

    @router.get("/trigger-services/{trigger_id}")
    async def trigger_service(trigger_id: str, _: Any = admin, s: Any = session) -> dict[str, Any]:
        found = next((i for i in await triggers_of(s) if i["id"] == trigger_id), None)
        if found is None:
            raise NotFound("wyzwalacz", trigger_id)
        source = found["config"]["source"]
        return {"device_id": source["device_id"], "trigger": source["trigger"]}

    @router.post("/trigger-services")
    async def add_trigger(body: SaveTrigger, p: Any = admin, s: Any = session) -> dict[str, str]:
        return await write_trigger(s, p, body, None)

    @router.put("/trigger-services/{trigger_id}")
    async def change_trigger(
        trigger_id: str, body: SaveTrigger, p: Any = admin, s: Any = session
    ) -> dict[str, str]:
        return await write_trigger(s, p, body, trigger_id)

    async def uninstall(s: Any, actor: Any) -> None:
        """Przy usuwaniu dodatku: serwery MCP urządzeń znikają, urządzenia i operacje zostają w danych. Wyzwalacze
        są tylko zatrzymane, bo razem z usługą zniknąłby jej dziennik zdarzeń."""
        for item in await triggers_of(s):
            await host.set_trigger_enabled(s, item["id"], False)
        for device in store.devices().values():
            if device["mcp_server_id"]:
                await host.delete_mcp_server(s, actor, device["mcp_server_id"])
                device["mcp_server_id"] = None
                store.put(device)
        await s.commit()

    router.uninstall = uninstall  # type: ignore[attr-defined]
    router.trigger_stream = trigger_stream  # type: ignore[attr-defined]
    return router
