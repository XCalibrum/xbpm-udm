# SPDX-License-Identifier: Apache-2.0
"""Ramię i kamera bez sprzętu: kinematyka, symulator (nasz protokół i HTTP producenta), kalibracja, ruch."""

from __future__ import annotations

import json
import math
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from udm_addon import (  # noqa: E402
    acebott, arm, executors, helpers, mcp_stdio, operations, profiles, robot, sim, store, vision,
)


def ready(kind, device_kind="sim"):
    raw = profiles.operations_for((kind,))[0]
    return operations.validate(raw, device_kind)


def run(device, kind, **args):
    return executors.run(device, ready(kind, device["kind"]), args)


@pytest.fixture
def device(tmp_path):
    return {"id": "sim1", "kind": "sim", "name": "Symulator", "address": "sim", "info": {},
            "allow_writes": True, "arm": {"driver": "acebott"}, "_dir": str(tmp_path)}


def world(device):
    return json.loads((Path(device["_dir"]) / "sim1.world.json").read_text("utf-8"))


def calibrate(device):
    """To samo, co robi użytkownik: ramię w punkt, zdjęcie, kliknięcie końcówki chwytaka."""
    clicked = []
    height = robot.settings_of(device)["block_h"]
    for point in robot.calibration_points(device):
        robot.show_point(device, point["x"], point["y"])
        frame = robot.snapshot(device)
        u, v = sim.project((point["x"], point["y"], height))
        x, y = int(u), int(v)
        # w tym miejscu zdjęcia naprawdę jest czarna końcówka
        assert frame.rgb[(y * frame.width + x) * 3] < 60
        clicked.append({**point, "u": u / frame.width, "v": v / frame.height})
    device["arm"]["calibration"] = robot.calibrate(device, clicked)
    return device["arm"]["calibration"]


@pytest.mark.parametrize("geometry", [arm.Geometry(), acebott.geometry(acebott.SETTINGS)])
def test_kinematics_round_trip_and_clear_errors(geometry):
    reached = 0
    for r in range(60, 240, 10):
        for z in (15, 25, 80):
            for azimuth in (-40, 0, 40):
                x, y = r * math.cos(math.radians(azimuth)), r * math.sin(math.radians(azimuth))
                try:
                    angles = arm.inverse(geometry, x, y, z)
                except arm.Unreachable:
                    continue
                reached += 1
                assert math.dist(arm.forward(geometry, *angles), (x, y, z)) < 0.5
    assert reached > 60
    with pytest.raises(arm.Unreachable, match="Za daleko"):
        arm.inverse(geometry, 400, 0, 20)
    with pytest.raises(arm.Unreachable, match="obrotu"):
        arm.inverse(geometry, -100, 1, 20)


def test_profile_operations_cannot_be_weakened():
    raw = {"name": "pick_at", "type": "arm.pick", "permission": "read", "params": [], "config": {"x": 1}}
    op = operations.validate(raw, "serial")
    assert op["permission"] == "control" and [p["name"] for p in op["params"]] == ["x", "y"] and op["config"] == {}
    with pytest.raises(operations.Invalid):
        operations.validate(raw, "printer")
    with pytest.raises(operations.Invalid):
        operations.check_args(op, {"x": 1000, "y": 0})
    good, problems = operations.validate_all(profiles.operations_for(tuple(profiles.TYPES), "en"), "network")
    assert not problems and len(good) == len(profiles.TYPES)
    assert not set(profiles.TYPES) & set(operations.types_for("serial"))  # AI ich nie proponuje


def test_motion_needs_consent_but_stop_and_reads_do_not(device):
    device["allow_writes"] = False
    with pytest.raises(executors.DeviceError, match="zapis jest wyłączony"):
        run(device, "arm.home")
    assert run(device, "arm.stop") == {"stopped": True}
    assert run(device, "arm.state")["gripper_open_percent"] == 100
    assert run(device, "camera.photo")["width"] == 640


def test_simulator_calibrate_find_and_move_a_block(device):
    with pytest.raises(executors.DeviceError, match="nie jest skalibrowana"):
        run(device, "arm.move_object", color="red", x=130, y=-20)
    assert "note" in run(device, "camera.find")
    calibration = calibrate(device)
    assert calibration["max_error"] < 2

    found = {o["color"]: o for o in run(device, "camera.find")["objects"]}
    for block in world(device)["blocks"]:
        seen = found[block["color"]]
        assert math.dist((seen["x"], seen["y"]), (block["x"], block["y"])) < 8, (seen, block)
        assert seen["reachable"] and 18 < seen["size_mm"] < 40

    result = run(device, "arm.move_object", color="red", x=130, y=-5)
    assert result["verified"], result
    red = next(b for b in world(device)["blocks"] if b["color"] == "red")
    assert math.dist((red["x"], red["y"]), (130, -5)) < 10 and red["z"] == 0 and world(device)["holding"] is None

    # to samo w dwóch krokach, z chwytem i odłożeniem
    run(device, "arm.pick_object", color="blue")
    assert world(device)["holding"] is not None
    run(device, "arm.place", x=110, y=20)
    blue = next(b for b in world(device)["blocks"] if b["color"] == "blue")
    assert math.dist((blue["x"], blue["y"]), (110, 20)) < 4


def test_clear_errors_before_any_movement(device):
    calibrate(device)
    before = world(device)["pose"]
    with pytest.raises(executors.DeviceError, match="poza zasięgiem|Za daleko"):
        run(device, "arm.move_object", color="red", x=290, y=0)
    with pytest.raises(executors.DeviceError, match="Za daleko"):
        run(device, "arm.pick", x=280, y=0)
    assert world(device)["pose"] == before
    with pytest.raises(executors.DeviceError, match="nie widzi"):
        run(device, "arm.pick_object", color="green")


def test_straight_descent_and_safe_travel(device):
    board = sim.Board(sim.Sim(instant=True))
    link = acebott.Link(board, Path(device["_dir"]) / "p.json", sleep=lambda _: None)
    robot_arm = arm.Arm(link, Path(device["_dir"]) / "stop")
    g = robot_arm.geometry
    robot_arm.run(arm.goto(g, robot_arm.state()["angles"], (120, 40, 15), 80))
    board.log.clear()
    robot_arm.run(arm.goto(g, robot_arm.state()["angles"], (130, -45, 15), 80))
    servo, tips = list(acebott.servo_of(link.settings, *link.pose[:3])), []
    center = link.settings["base_center"]
    pose = [None] * 3
    for val, values in board.log:
        if val in (25, 26, 27):
            pose[val - 25] = values[val - 25]
            if None not in pose:
                tips.append(arm.forward(g, pose[0] - center, 180 - pose[1], pose[2] - 180))
    assert math.dist(tips[-1], (130, -45, 15)) < 4 and servo
    # poza pionowym zjazdem i podjazdem chwytak nie schodzi nisko
    for x, y, z in tips:
        if math.hypot(x - 120, y - 40) > 8 and math.hypot(x - 130, y + 45) > 8:
            assert z > 60, (x, y, z)


def test_vendor_protocol_never_sends_a_zero_to_an_active_joint(device):
    board = sim.Board(sim.Sim(instant=True))
    link = acebott.Link(board, Path(device["_dir"]) / "p.json", sleep=lambda _: None)
    link.request("move base=10 shoulder=90 elbow=-90")
    link.request("grip 0")
    link.request("home")
    link.request("stop")
    previous = 3
    for val, (s1, s2, s3, s4) in board.log:
        if val in (21, 22, 23, 25, 26, 27):
            assert s1 and s2 and s3 and previous not in (28, 24)
        if val == 28:
            assert previous == 3 and s4 >= 90  # przed chwytakiem bezczynność, sam s4
        if val == 3 and previous == 28:
            assert s4 >= 90
        previous = val
    # pierwszy ruch po połączeniu to płynny dojazd, dopiero potem kroki
    assert [v for v, _ in board.log[:3]] == [22, 23, 21]
    assert acebott.looks_like(board)


def test_firmware_floor_limit_is_respected():
    g = acebott.geometry(acebott.SETTINGS)
    for shoulder in range(int(g.shoulder[0]), int(g.shoulder[1]), 5):
        for elbow in range(int(g.elbow[0]), int(g.elbow[1]), 5):
            z = arm.forward(g, 0, shoulder, elbow)[2]
            if z >= arm.MIN_Z:
                assert acebott.allowed(180 - shoulder, 180 + elbow), (shoulder, elbow, z)


def test_board_over_http_like_the_real_one(tmp_path):
    board = sim.Board(sim.Sim(instant=True))
    server = sim.http_server(board, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    device = {"id": "net1", "kind": "network", "name": "Ramię", "address": "127.0.0.1", "info": {"ports": [8080]},
              "allow_writes": True, "arm": {"driver": "acebott", "port": port}, "_dir": str(tmp_path)}
    try:
        assert robot.identify(device) == {"driver": "acebott", "port": port}
        device["arm"]["camera"] = {"id": "sim", "sim": True}
        assert run(device, "arm.state")["note"]
        state = run(device, "arm.move_to", x=130, y=20, z=60)
        assert math.dist((state["x"], state["y"], state["z"]), (130, 20, 60)) < 4 and "note" not in state
        assert run(device, "camera.photo")["height"] == 480
    finally:
        server.shutdown()
        server.server_close()


def test_our_sketch_over_tcp_and_stop_during_a_move(tmp_path):
    world_sim = sim.Sim()
    server = sim.tcp_server(world_sim, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    device = {"id": "tcp1", "kind": "network", "name": "Szkic", "address": "127.0.0.1", "info": {},
              "allow_writes": True, "arm": {"driver": "xbpm", "port": server.server_address[1]}, "_dir": str(tmp_path)}
    try:
        assert robot.identify(device) == {"driver": "xbpm", "port": server.server_address[1]}
        failed: list[str] = []

        def move():
            try:
                run(device, "arm.move_to", x=20, y=150, z=80)
            except executors.DeviceError as exc:
                failed.append(str(exc))

        thread = threading.Thread(target=move)
        thread.start()
        for _ in range(200):
            if world_sim.motion:
                break
            threading.Event().wait(0.01)
        assert world_sim.motion
        assert run(device, "arm.stop") == {"stopped": True}
        thread.join(5)
        assert failed == ["Ruch zatrzymano."] and world_sim.motion is None
        assert math.dist(world_sim.tip(), (20, 150, 80)) > 20
    finally:
        server.shutdown()
        server.server_close()


def test_line_protocol_limits_and_serial_stream():
    s = sim.Sim(instant=True)
    assert s.handle("id").startswith("ok id=xbpm-arm")
    assert arm.geometry_from(s.handle("config")) == arm.Geometry()
    before = s.handle("state")
    assert s.handle("move base=10 shoulder=200") == "err limit joint=shoulder min=0.0 max=150.0"
    assert s.handle("state") == before
    assert s.handle("move base=nan") == "err syntax" and s.handle("dance") == "err unknown"
    rows = [b"id\n", b"", b"grip 200\n", None]
    sent: list[bytes] = []

    class Stream:
        def readline(self):
            return rows.pop(0)

        def write(self, data):
            sent.append(data)

    sim.serve_stream(s, Stream())
    assert sent[0].startswith(b"ok id=") and sent[1].startswith(b"err limit joint=grip")


def test_firmware_and_python_agree():
    """Te same komendy i te same wartości domyślne w config.h i w symulatorze."""
    root = Path(__file__).resolve().parents[1] / "firmware" / "xbpm_arm"
    config = dict(line.split()[1:3] for line in (root / "config.h").read_text("utf-8").splitlines()
                  if line.startswith("#define ") and len(line.split()) > 2)

    def number(name):
        return float(config[name].strip("()f").rstrip("f"))

    g = arm.Geometry()
    pairs = {"BASE_HEIGHT": g.base_h, "UPPER_ARM": g.upper, "FOREARM": g.fore, "TOOL_LENGTH": g.tool,
             "TOOL_Z": g.tool_z, "MAX_SPEED": g.speed, "BASE_MIN": g.base[0], "SHOULDER_MAX": g.shoulder[1],
             "ELBOW_MIN": g.elbow[0], "HOME_SHOULDER": g.home[1], "SERIAL_BAUD": arm.BAUD}
    for name, value in pairs.items():
        assert number(name) == value, name
    sketch = (root / "xbpm_arm.ino").read_text("utf-8")
    for command in ("id", "config", "state", "move", "grip", "open", "close", "home", "stop"):
        assert f'"{command}"' in sketch


def test_photo_reaches_the_agent_as_an_image(tmp_path):
    spec = tmp_path / "sim1.json"
    op = ready("camera.photo")
    spec.write_text(json.dumps({"id": "sim1", "kind": "sim", "name": "Symulator", "info": {}, "address": "sim",
                                "arm": {}, "operations": [op]}), "utf-8")
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "take_photo"}}
    result = mcp_stdio.handle(spec, message)["result"]
    assert not result["isError"]
    text, picture = result["content"]
    assert json.loads(text["text"]) == {"width": 640, "height": 480}
    assert picture["type"] == "image" and picture["mimeType"] == "image/png" and picture["data"].startswith("iVBOR")


def test_camera_device_acts_through_its_arm(tmp_path, monkeypatch):
    frame = vision.Frame(64, 48, bytes(sim.TABLE) * (64 * 48))
    monkeypatch.setattr(vision, "capture", lambda camera: frame)
    keeper = store.Store(tmp_path)
    camera = {"id": "cam1", "kind": "usb", "name": "Kamera", "address": "x", "info": {}, "allow_writes": False,
              "operations": [], "arm_id": "arm1"}
    arm_device = {"id": "arm1", "kind": "sim", "name": "Ramię", "address": "sim", "info": {}, "allow_writes": True,
                  "operations": [], "arm": {"camera": {"id": "cam1", "kind": "usb", "address": "x"}}}
    keeper.put(arm_device)
    keeper.put(camera)
    device = keeper.runtime(camera)
    find = operations.validate(profiles.operations_for(("camera.find",))[0], "usb")
    assert executors.run(device, find, {}) == {"objects": []}
    home = operations.validate(profiles.operations_for(("arm.home",))[0], "usb")
    assert executors.run(device, home, {})["gripper_open_percent"] == 100
    keeper.put({**arm_device, "allow_writes": False})  # zgoda cofnięta na ramieniu działa od razu
    with pytest.raises(executors.DeviceError, match="zapis"):
        executors.run(device, home, {})
    keeper.delete("arm1")
    assert not list(tmp_path.glob("specs/arm1.*"))


def test_blobs_and_homography():
    data = bytearray(bytes(sim.TABLE) * (100 * 100))
    for y in range(20, 30):
        data[(y * 100 + 60) * 3 : (y * 100 + 70) * 3] = bytes(sim.COLOURS["green"]) * 10
    found = vision.find_blobs(vision.Frame(100, 100, bytes(data)))
    assert [(b["color"], round(b["u"], 2), round(b["v"], 2)) for b in found] == [("green", 0.65, 0.25)]
    square = [{"u": u, "v": v, "x": 100 + 200 * u, "y": 50 - 100 * v} for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))]
    h = vision.homography(square)["h"]
    assert vision.apply(h, 0.5, 0.5) == pytest.approx((200, 0))
    with pytest.raises(executors.DeviceError, match="linii"):
        vision.homography([{"u": i / 10, "v": i / 10, "x": i, "y": i} for i in range(4)])


@pytest.mark.skipif(not helpers.find("ffmpeg"), reason="brak ffmpeg")
def test_still_frame_through_ffmpeg(monkeypatch):
    """Sztuczne źródło ffmpeg zamiast kamery: żadna prawdziwa kamera nie jest włączana."""
    source = ["-f", "lavfi", "-i", "color=c=0xd22828:s=1280x720:r=30"]
    monkeypatch.setattr(vision.listen, "camera_input", lambda device, config: source)
    frame = vision.capture({"kind": "usb", "address": "x"})
    assert (frame.width, frame.height) == (640, 360) and frame.rgb[0] > 190 and frame.rgb[1] < 60
    assert frame.png().startswith(b"\x89PNG")
