# SPDX-License-Identifier: Apache-2.0
"""Wyzwalacze: odczyt komunikatów, warunki, źródła i proces nasłuchu (bez XBPM i bez sprzętu)."""

from __future__ import annotations

import asyncio
import shutil
import socket
import sys
import threading
import time
from contextlib import aclosing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from udm_addon import events, generator, helpers, inputs, listen  # noqa: E402
from udm_addon.executors import DeviceError  # noqa: E402
from udm_addon.hub import Hub, Previews  # noqa: E402

SERIAL = {"id": "s", "key": "serial:1", "kind": "serial", "name": "Piec", "address": "COM9", "info": {}}
MOUSE = {"id": "m", "key": "input:1", "kind": "input", "name": "Mysz", "address": "x", "info": {"input": "mouse"}}
KEYS = {**MOUSE, "info": {"input": "keyboard"}}
NETWORK = {"id": "n", "key": "network:127.0.0.1", "kind": "network", "name": "Waga", "address": "127.0.0.1", "info": {}}


def trigger(device=SERIAL, **over):
    raw = {
        "name": "Gorąco",
        "event_name": "goraco",
        "source": {"type": "serial.lines", "config": {"baud": 9600}},
        "template": "T:{temp} H:{hum}",
        "conditions": [{"field": "temp", "op": "gt", "value": 80}],
    }
    return events.validate(raw | over, device)


def test_template_reads_fields_and_skips_other_lines():
    assert events.read_template("T:{temp} H:{hum}", "ok T:21.5 H:40") == {"temp": 21.5, "hum": 40}
    assert events.read_template("T:{temp} H:{hum}", "start") is None
    assert events.read_template("ID={id};", "ID=007;x") == {"id": "007"}  # zera na początku to nie liczba
    for bad in ("bez pól", "{a}{b}", "{a} {a}"):
        with pytest.raises(events.Invalid):
            events.read_template(bad, "x")


def test_hostile_template_is_linear():
    template = "".join(f"a{{f{i}}}" for i in range(50)) + "b"
    started = time.monotonic()
    assert events.read_template(template, "a" * 4000) is None
    assert time.monotonic() - started < 1


def test_gate_conditions_once_cooldown_and_limit():
    gate = events.Gate(trigger(once=True), "Piec")
    seen = [bool(gate.accept({"text": f"T:{t} H:1"}, now)) for now, t in enumerate([70, 90, 95, 60, 85])]
    assert seen == [False, True, False, False, True]
    payload = events.Gate(trigger(), "Piec").accept({"text": "T:90 H:1"}, 0)
    assert payload["temp"] == 90 and payload["device"] == "Piec" and payload["text"] == "T:90 H:1"
    slow = events.Gate(trigger(cooldown_s=10), "Piec")
    assert [bool(slow.accept({"text": "T:90 H:1"}, now)) for now in (0, 5, 11)] == [True, False, True]
    flood = events.Gate(trigger(), "Piec")
    assert sum(bool(flood.accept({"text": "T:90 H:1"}, i / 100)) for i in range(200)) == events.MAX_PER_MINUTE
    assert flood.accept({"text": "T:90 H:1"}, 70)


def test_json_line_and_nested_condition():
    nested = trigger(template="", conditions=[{"field": "s.on", "op": "eq", "value": True}])
    assert events.Gate(nested, "x").accept({"text": '{"s": {"on": true}}'})["s"] == {"on": True}
    assert events.Gate(nested, "x").accept({"text": '{"s": {"on": false}}'}) is None
    assert events.Gate(nested, "x").accept({"text": "zwykły tekst"}) is None


@pytest.mark.parametrize(
    ("device", "source"),
    [
        (SERIAL, {"type": "input.key"}),
        (SERIAL, {"type": "shell"}),
        (SERIAL, {"type": "serial.lines", "config": {"baud": 1}}),
        (MOUSE, {"type": "input.scan"}),
        (NETWORK, {"type": "camera.motion", "config": {"scheme": "file", "path": "/x"}}),
        (NETWORK, {"type": "camera.motion", "config": {"path": "//evil.example/x"}}),
        (NETWORK, {"type": "poll.change", "config": {"request": {"type": "http.request", "config": {"method": "POST", "path": "/x"}}}}),
        (NETWORK, {"type": "poll.change", "config": {"interval_s": 0, "request": {"type": "ipp.status"}}}),
        (NETWORK, {"type": "poll.change", "config": {"request": {"type": "tcp.exchange", "config": {"port": 1, "send": "{x}"}}}}),
    ],
)
def test_bad_sources_are_refused(device, source):
    with pytest.raises(events.Invalid):
        events.source(source, device)


def test_try_out_counts_matching_messages():
    result = events.try_out(trigger(), [{"text": "T:10 H:1"}, {"text": "T:99 H:2"}, {"text": "szum"}], "Piec")
    assert result["matches"] == [1] and result["sample"]["temp"] == 99


def test_listenable_events_of_a_device():
    read = {"name": "t", "title": "Temperatura", "type": "http.request", "permission": "read", "params": [],
            "config": {"scheme": "http", "method": "GET", "port": 80, "path": "/t"}}
    device = {**NETWORK, "operations": [read, {**read, "permission": "control"}], "events": [read]}
    found = events.listenable(device)
    polled = [e for e in found if e["source"]["type"] == "poll.change"]
    assert [(e["title"], e["command"]) for e in polled] == [("Temperatura", "http.request GET /t")]
    assert [e["id"] for e in found[1:]] == ["tcp.lines", "camera.motion", "device.presence"]
    config = polled[0]["source"]["config"] | {"interval_s": 60}
    assert events.source({"type": "poll.change", "config": config}, device)["config"]["interval_s"] == 60
    printer = {**NETWORK, "kind": "printer"}
    assert [e["command"] for e in events.listenable(printer)][:2] == ["printer.status", "printer.jobs"]
    assert events.source({"type": "device.presence"}, MOUSE)["config"] == {"interval_s": 3}


def test_trigger_prompt_has_only_allowed_sources():
    text = generator.build_trigger_prompt(MOUSE)
    assert "input.button" in text and "input.key" not in text


def test_preset_disappears_with_its_read():
    read = {"name": "s", "title": "Stan", "type": "printer.status", "config": {}}
    config = {"interval_s": 30, "watch": "", "request": {"type": "printer.status", "config": {}}}
    preset = {"event_name": "e", "source": {"type": "poll.change", "config": config}, "template": "", "conditions": []}
    printer = {**NETWORK, "kind": "printer", "presets": [preset]}
    assert [p["trigger"] for p in events.presets(printer)] == [preset]
    assert events.presets({**NETWORK, "presets": [preset], "events": [read | {"type": "ipp.jobs"}]}) == []


def test_events_prompt_lists_reads_only():
    text = generator.build_events_prompt(NETWORK, ["http.request GET /t"])
    assert "http.request GET /t" in text and "serial.exchange" not in text
    assert generator.parse('x {"events": [1]}', "events") == [1]


# ---------------------------------------------------------------- źródła


def test_lines_split_and_binary():
    lines = listen.Lines()
    assert lines.feed(b"a\r\nb") == [{"text": "a"}]
    assert lines.feed(b"c\n\n") == [{"text": "bc"}]
    assert lines.feed(b"bez konca") == [] and lines.flush() == [{"text": "bez konca"}]
    assert lines.feed(b"\x02\xff\n")[0]["hex"] == "02 ff"


def test_mouse_flags():
    assert inputs.mouse_events(0x0001, 0) == [{"button": "left", "action": "press"}]
    assert inputs.mouse_events(0x0400, 0xFF88)[0]["direction"] == "down"
    assert inputs.mouse_events(0x0040, 1)[0]["button"] == "back"


def test_scan_ignores_human_typing():
    fast, slow = inputs.Scan(), inputs.Scan()
    assert [fast.add(c, i * 0.01) for i, c in enumerate("590123\r")][-1] == "590123"
    assert [slow.add(c, i * 0.2) for i, c in enumerate("haslo\r")][-1] is None


def test_linux_devices_and_events():
    text = (
        'I: Bus=0003 Vendor=046d Product=c077 Version=0111\nN: Name="USB Mouse"\nP: Phys=usb-1/input0\n'
        "H: Handlers=mouse0 event5 \nB: EV=17\n\n"
        'I: Bus=0003 Vendor=05e0 Product=1200 Version=0110\nN: Name="Scanner"\nP: Phys=usb-2/input0\n'
        "H: Handlers=sysrq kbd event7 leds \nB: EV=120013\n\n"
        'N: Name="Power Button"\nH: Handlers=kbd event1 \nB: EV=3\n'
    )
    found = inputs.linux_devices(text)
    assert [(d["product"], d["input"], d["path"]) for d in found] == [
        ("USB Mouse", "mouse", "/dev/input/event5"), ("Scanner", "keyboard", "/dev/input/event7"),
    ]
    click = inputs.linux_events("input.button", {"press"})
    assert click(1, 0x110, 1, 0) == [{"button": "left", "action": "press"}] and click(1, 0x110, 0, 0) == []
    scan = inputs.linux_events("input.scan", set())
    pressed = [(42, 1), (30, 1), (42, 0), (2, 1), (3, 1), (28, 1)]  # Shift+a, 1, 2, Enter
    out = [m for i, (code, value) in enumerate(pressed) for m in scan(1, code, value, i * 0.01)]
    assert out == [{"code": "A12"}]


def test_poll_reports_only_changes():
    values = iter([{"t": 1, "n": 1}, {"t": 1, "n": 2}, {"t": 2, "n": 3}])
    seen: list[dict] = []

    def read():
        try:
            return next(values)
        except StopIteration:
            raise DeviceError("koniec") from None

    config = {"interval_s": 5, "watch": "t", "request": {"type": "http.request", "config": {}}}
    with pytest.raises(DeviceError):
        listen.poll_change(NETWORK, config, seen.append, lambda: None, read, lambda _s: None)
    assert seen == [{"t": 2, "n": 3, "changed": ["t", "n"], "previous": {"t": 1, "n": 2}}]


def test_motion_starts_once_and_again_after_quiet():
    motion = listen.Motion(2)
    dark, light = bytes(2304), bytes([200]) * 2304
    frames = [dark] * 14 + [light, dark, light] + [light] * listen.QUIET + [dark]
    assert [i for i, f in enumerate(frames) if motion.add(f)] == [14, len(frames) - 1]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="brak ffmpeg")
def test_camera_pipeline_on_synthetic_picture():
    """Obraz testowy: przez 6 s nieruchomy, potem zmienia kolor."""
    picture = "color=black:size=320x240:rate=8:duration=6[a];color=white:size=320x240:rate=8:duration=2[b];[a][b]concat"
    seen: list[dict] = []
    ready: list[bool] = []
    with pytest.raises(DeviceError):  # koniec obrazu to błąd nasłuchu
        listen.watch_frames(["-f", "lavfi", "-i", picture], 2, seen.append, lambda: ready.append(True))
    assert ready == [True] and seen == [{"motion": 100.0}]


# ---------------------------------------------------------------- proces nasłuchu


@pytest.fixture
def device_port():
    """Udawane urządzenie: po połączeniu wysyła dwa wiersze i utrzymuje połączenie."""
    server = socket.create_server(("127.0.0.1", 0))
    connections: list[socket.socket] = []

    def serve() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            connections.append(conn)
            conn.sendall(b"T:20 H:1\nT:95 H:2\n")

    threading.Thread(target=serve, daemon=True).start()
    yield server.getsockname()[1], connections
    server.close()
    for conn in connections:
        conn.close()


def test_worker_is_shared_and_stops(tmp_path, device_port):
    port, connections = device_port
    source = {"type": "tcp.lines", "config": {"port": port}}

    async def take(hub: Hub, count: int) -> list:
        got: list = []
        async with aclosing(hub.listen(NETWORK, source)) as messages:
            async for message in messages:
                got.append(message)
                if len(got) == count:
                    return got
        return got

    async def scenario() -> None:
        hub = Hub(tmp_path)
        first, second = await asyncio.wait_for(asyncio.gather(take(hub, 3), take(hub, 3)), 30)
        assert first == second == [None, {"text": "T:20 H:1"}, {"text": "T:95 H:2"}]
        assert len(connections) == 1  # dwaj odbiorcy, jedno połączenie z urządzeniem
        assert hub._workers == {}
        connections[0].settimeout(10)
        try:
            assert await asyncio.to_thread(connections[0].recv, 1) == b""  # proces zakończony
        except ConnectionResetError:
            pass

    asyncio.run(scenario())


def test_worker_error_reaches_the_listener(tmp_path):
    source = {"type": "tcp.lines", "config": {"port": 1}}

    async def scenario() -> dict:
        previews = Previews(Hub(tmp_path))
        ident = previews.start(NETWORK, source)
        for _ in range(150):
            await asyncio.sleep(0.1)
            state = previews.read(ident, NETWORK["id"], 0)
            if state["error"]:
                break
        assert previews.read(ident, "inne", 0) is None
        return state

    state = asyncio.run(scenario())
    assert state["error"] and not state["ready"]


# ---------------------------------------------------------------- pomoc


def test_missing_helper_and_install(tmp_path, monkeypatch):
    camera = {**NETWORK, "kind": "usb", "info": {"device_class": "Camera"}}
    monkeypatch.setattr(helpers, "_state", {})
    monkeypatch.setattr(helpers.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(helpers.shutil, "which", lambda name: "winget.exe" if name == "winget" else None)
    calls = []

    def fake_run(args, **_):
        calls.append(args)
        exe = tmp_path / "Microsoft/WinGet/Packages/Gyan.FFmpeg_x/bin/ffmpeg.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")

    monkeypatch.setattr(helpers.subprocess, "run", fake_run)
    found = {e["id"]: e["missing"] for e in events.listenable(camera)}
    assert found["device.presence"] == [] and found["camera.motion"][0]["can_install"]
    with pytest.raises(ValueError):
        helpers.install("format")
    helpers.install("ffmpeg")
    for _ in range(100):
        if not helpers._state["ffmpeg"]["busy"]:
            break
        time.sleep(0.02)
    assert calls[0][:4] == ["winget.exe", "install", "--id", "Gyan.FFmpeg"]
    assert helpers._state["ffmpeg"]["error"] is None and helpers.missing("camera.motion") == []


def test_advice_is_optional():
    assert generator.advice('{"events": [], "advice": " Zainstaluj sterownik CH340. "}', "events") == "Zainstaluj sterownik CH340."
    assert generator.advice('{"events": []}', "events") == ""
    assert "zajęty" in generator.build_help_prompt(SERIAL, "Port zajęty", "nasłuch")


def test_offline_install_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setattr(helpers, "_state", {})
    monkeypatch.setattr(helpers, "find", lambda name: None)
    monkeypatch.setattr(helpers, "_online", lambda: False)
    failed = helpers.subprocess.CompletedProcess([], 1, b"0x80072ee7", b"")
    monkeypatch.setattr(helpers.subprocess, "run", lambda *a, **k: failed)
    helpers._install("ffmpeg", "winget.exe")
    error = helpers.missing("camera.motion")[0]["error"]
    assert "nie ma dostępu do Internetu" in error and "https://ffmpeg.org" in error
