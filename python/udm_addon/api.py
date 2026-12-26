# SPDX-License-Identifier: Apache-2.0
"""API dodatku. Wszystko tylko dla administratora (``host.admin``).

Korzystają z urządzeń agenci: administrator dodaje serwer MCP urządzenia do wybranych skilli.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import DomainError, NotFound
from udm_addon import discovery, executors, generator, operations
from udm_addon.store import Store, device_id

SERVER_SCRIPT = Path(__file__).resolve().parent / "mcp_stdio.py"


class NewDevice(BaseModel):
    host: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=80)


class Change(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    allow_writes: bool | None = None


class Scan(BaseModel):
    cidr: str = Field(max_length=40)


class Generate(BaseModel):
    hint: str = Field(default="", max_length=4000)


class Operations(BaseModel):
    operations: list[dict[str, Any]] = Field(max_length=operations.MAX_OPERATIONS)


class Run(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)


class Attach(BaseModel):
    attached: bool


class NewSkill(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class Model(BaseModel):
    runtime: str = Field(default="", max_length=40)
    model: str = Field(default="", max_length=200)


def _bad(message: str) -> DomainError:
    return DomainError("udm.invalid", message, status_code=422)


def server_name(device: dict[str, Any]) -> str:
    return f"UDM {device['name']} [{device['id'][:4]}]"


def create_router(host: Any) -> APIRouter:
    router = APIRouter(tags=["udm"])
    store = Store(host.data_dir)
    #: znalezione skanem sieci, jeszcze niezapisane
    scanned: dict[str, dict[str, Any]] = {}
    admin = Depends(host.admin)
    session = Depends(host.db_session)

    def known(found: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": device_id(found["key"]),
            **{k: found[k] for k in ("key", "kind", "name", "address", "info")},
            "allow_writes": False,
            "operations": [],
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
            if device["kind"] == "network":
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
        await publish(s, p, device)
        return await one(s, ident)

    @router.delete("/devices/{ident}", status_code=204)
    async def forget(ident: str, p: Any = admin, s: Any = session) -> None:
        device = await find(ident)
        if device["mcp_server_id"]:
            await host.delete_mcp_server(s, p, device["mcp_server_id"])
            await s.commit()
        store.delete(ident)
        scanned.pop(device["key"], None)

    @router.post("/devices/{ident}/generate")
    async def generate(ident: str, body: Generate, p: Any = admin) -> dict[str, Any]:
        """Propozycja od AI. Nic nie zapisuje: administrator wybiera, co udostępnić."""
        device = await find(ident)
        choice = store.settings()
        reply = await host.ask_ai(
            generator.build_prompt(device, body.hint),
            system=generator.SYSTEM,
            runtime=choice["runtime"],
            model=choice["model"],
            owner_id=p.user_id,
        )
        if not reply:
            raise DomainError(
                "udm.no_answer",
                "AI nie odpowiedziała. Sprawdź model w Ustawieniach, zakładka Dodatki.",
                status_code=502,
            )
        try:
            proposed = generator.parse(reply)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        good, problems = operations.validate_all(proposed, device["kind"])
        return {"operations": good, "rejected": problems}

    @router.put("/devices/{ident}/operations")
    async def save(ident: str, body: Operations, p: Any = admin, s: Any = session) -> dict[str, Any]:
        device = await find(ident)
        good, problems = operations.validate_all(body.operations, device["kind"])
        if problems:
            raise _bad("; ".join(problems[:5]))
        device["operations"] = good
        await publish(s, p, device)
        return await one(s, ident)

    @router.post("/devices/{ident}/operations/{name}/run")
    async def try_out(ident: str, name: str, body: Run, _: Any = admin) -> dict[str, Any]:
        device = await find(ident)
        op = next((o for o in device["operations"] if o["name"] == name), None)
        if op is None:
            raise NotFound("operacja", name)
        try:
            result = await asyncio.to_thread(executors.run, device, op, body.arguments)
        except (operations.Invalid, executors.DeviceError, ImportError, ValueError) as exc:
            raise _bad(str(exc)) from None
        return {"result": result}

    @router.get("/devices/{ident}/usage")
    async def usage(ident: str, p: Any = admin, s: Any = session) -> dict[str, Any]:
        device = await find(ident)
        if not device["mcp_server_id"]:
            return {"skills": [], "agents": []}
        return await host.mcp_server_usage(s, p, device["mcp_server_id"])

    @router.get("/skills")
    async def skills(q: str = "", p: Any = admin, s: Any = session) -> dict[str, Any]:
        return {"items": await host.skills(s, p, q)}

    async def server_of(ident: str) -> str:
        device = await find(ident)
        if not device["mcp_server_id"]:
            raise _bad("Najpierw zapisz operacje urządzenia.")
        return str(device["mcp_server_id"])

    @router.put("/devices/{ident}/skills/{skill_id}", status_code=204)
    async def attach(
        ident: str, skill_id: str, body: Attach, p: Any = admin, s: Any = session
    ) -> None:
        await host.set_skill_server(s, p, skill_id, await server_of(ident), body.attached)
        await s.commit()

    @router.post("/devices/{ident}/skills", status_code=204)
    async def new_skill(ident: str, body: NewSkill, p: Any = admin, s: Any = session) -> None:
        device = await find(ident)
        instructions = f"Narzędzia tego skilla obsługują urządzenie „{device['name']}”."
        await host.create_skill(s, p, body.name.strip(), instructions, await server_of(ident))
        await s.commit()

    @router.get("/settings")
    async def settings(_: Any = admin) -> dict[str, str]:
        return store.settings()

    @router.put("/settings")
    async def save_settings(body: Model, _: Any = admin) -> dict[str, str]:
        store.save_settings(body.runtime, body.model)
        return store.settings()

    async def uninstall(s: Any, actor: Any) -> None:
        """Przy usuwaniu dodatku: serwery MCP urządzeń znikają, urządzenia i operacje zostają w danych."""
        for device in store.devices().values():
            if device["mcp_server_id"]:
                await host.delete_mcp_server(s, actor, device["mcp_server_id"])
                device["mcp_server_id"] = None
                store.put(device)
        await s.commit()

    router.uninstall = uninstall  # type: ignore[attr-defined]
    return router
