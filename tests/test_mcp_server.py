"""Tests for the neon-pet JSON-RPC stdio MCP server."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

from neon_pet.mcp_server import process_jsonrpc_line


def test_mcp_initialize_and_tools_list() -> None:
    init_resp = process_jsonrpc_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            }
        )
    )
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "neon-pet"

    list_resp = process_jsonrpc_line(
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    )
    assert list_resp is not None
    names = [tool["name"] for tool in list_resp["result"]["tools"]]
    assert names == ["pet_say", "pet_sprite", "pet_bus"]


def test_mcp_pet_say_delivers_command_over_unix_socket(tmp_path: Path) -> None:
    sock_path = tmp_path / "pet.sock"
    received: list[dict[str, object]] = []

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(2)

    def accept_one() -> None:
        conn, _ = server.accept()
        with conn:
            data = conn.recv(4096).decode("utf-8").strip()
            received.append(json.loads(data))
        server.close()

    thread = threading.Thread(target=accept_one, daemon=True)
    thread.start()

    resp = process_jsonrpc_line(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "pet_say",
                    "arguments": {"text": "Hello from MCP", "pose": "headpat"},
                },
            }
        ),
        socket_path=sock_path,
    )
    thread.join(timeout=2.0)

    assert resp is not None
    assert resp["result"]["isError"] is False
    assert received == [{"cmd": "say", "text": "Hello from MCP", "pose": "headpat"}]
