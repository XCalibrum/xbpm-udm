# SPDX-License-Identifier: Apache-2.0
"""Walidacja operacji i wykonawcy na udawanych urządzeniach (bez XBPM i bez sprzętu)."""

from __future__ import annotations

import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from udm_addon import discovery, executors, generator, mcp_stdio, operations  # noqa: E402


def op(**over):
    raw = {
        "name": "set_temp",
        "type": "tcp.exchange",
        "permission": "control",
        "params": [{"name": "temp", "type": "integer", "minimum": 0, "maximum": 260}],
        "config": {"port": 9100, "send": "M104 S{temp}", "wait_ms": 200},
    }
    return raw | over


def test_parameters_and_permission_floor():
    good = operations.validate(op(permission="read"), "network")
    assert good["permission"] == "control"
    with pytest.raises(operations.Invalid):
        operations.check_args(good, {"temp": 500})
    with pytest.raises(operations.Invalid):
        operations.check_args(good, {"temp": True})
    with pytest.raises(operations.Invalid):
        operations.check_args(good, {"temp": 1, "extra": 1})


@pytest.mark.parametrize(
    "bad",
    [
        op(type="serial.exchange"),
        op(config={"port": 9100, "send": "M104\nM112"}),
        op(params=[]),
        op(type="http.request", config={"path": "//evil.example/x"}),
        op(type="http.request", config={"path": "/a/../b"}),
        op(name="Bad Name"),
    ],
)
def test_rejects_unsafe_definitions(bad):
    with pytest.raises(operations.Invalid):
        operations.validate(bad, "network")


def test_argument_cannot_inject_a_second_command():
    with pytest.raises(operations.Invalid):
        operations.render_command("say {x}", {"x": "a\nM112"})
    assert operations.render_path("/f/{x}", {"x": "a/b?c"}) == "/f/a%2Fb%3Fc"
    assert operations.render_json({"t": "{x}", "s": "v{x}"}, {"x": 5}) == {"t": 5, "s": "v5"}


def test_only_local_network_addresses():
    for host in ("8.8.8.8", "169.254.169.254", "0.0.0.0", "a/b"):
        with pytest.raises(ValueError):
            discovery.resolve_private(host)
    with pytest.raises(ValueError):
        discovery.scan("10.0.0.0/8")


def test_writes_need_consent_and_reach_the_device():
    server = socket.create_server(("127.0.0.1", 0))
    received: list[bytes] = []

    def serve():
        conn, _ = server.accept()
        with conn:
            received.append(conn.recv(100))
            conn.sendall(b"ok\n")

    threading.Thread(target=serve, daemon=True).start()
    port = server.getsockname()[1]
    good = operations.validate(op(config={"port": port, "send": "M104 S{temp}"}), "network")
    device = {"address": "127.0.0.1", "allow_writes": False}
    with pytest.raises(executors.DeviceError):
        executors.run(device, good, {"temp": 200})
    device["allow_writes"] = True
    assert executors.run(device, good, {"temp": 200}) == {"reply": "ok\n"}
    assert received == [b"M104 S200\n"]


def test_http_and_ipp():
    ipp = (
        executors.ipp_request(0x000B, "ipp://x/ipp/print", [])[:8]
        + b"\x04"
        + executors._attribute(0x42, "printer-name", "Biuro")
        + b"\x03"
    )
    ipp = ipp[:2] + b"\x00\x00" + ipp[4:]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._reply(json.dumps({"path": self.path}).encode())

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self._reply(ipp)

        def _reply(self, body: bytes):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    device = {"address": "127.0.0.1"}
    get = operations.validate(
        op(type="http.request", permission="read", params=[],
           config={"port": port, "path": "/status", "query": {"a": "1"}}),
        "network",
    )
    assert executors.run(device, get, {})["data"] == {"path": "/status?a=1"}
    status = operations.validate(
        op(type="ipp.status", permission="read", params=[], config={"port": port}), "network"
    )
    assert executors.run(device, status, {}) == {"printer-name": "Biuro"}
    server.shutdown()


def test_mcp_protocol(tmp_path: Path):
    info = operations.validate(
        {"name": "info", "type": "device.info", "permission": "read", "config": {}}, "usb"
    )
    spec = tmp_path / "d.json"
    spec.write_text(json.dumps({"name": "Czytnik", "kind": "usb", "operations": [info]}), "utf-8")

    def ask(method, **params):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return mcp_stdio.handle(spec, message)

    assert ask("initialize", protocolVersion="2025-03-26")["result"]["protocolVersion"] == "2025-03-26"
    assert [t["name"] for t in ask("tools/list")["result"]["tools"]] == ["info"]
    assert ask("tools/call", name="info")["result"]["isError"] is False
    assert ask("tools/call", name="nope")["result"]["isError"] is True
    spec.unlink()
    assert "error" in ask("tools/list")


def test_reads_ai_reply_with_surrounding_text():
    assert generator.parse('Oto {x}: ```json\n{"operations": [1]}\n```') == [1]
    with pytest.raises(ValueError):
        generator.parse("nie wiem")
