"""Tests for the shared pet message bus, per-profile cursors, hook injection, and MCP tool."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from neon_pet.paths import ENV_DATA_DIR
from neon_pet.paths import ENV_PROFILE
from neon_pet.bus import read_bus_messages
from neon_pet.bus import append_bus_message
from neon_pet.hook import handle_hook_event
from neon_pet.bus import consume_unseen_bus_messages
from neon_pet.mcp_server import process_jsonrpc_line


def test_bus_append_read_and_exclude_sender(tmp_path: Path) -> None:
    bus_path = tmp_path / "bus.jsonl"
    assert append_bus_message("neon", "...", bus_path=bus_path) is None
    assert append_bus_message("neon", "Looking at screen...", bus_path=bus_path) is None

    append_bus_message("neon", "Ahoj všem!", now_ms=1000, bus_path=bus_path)
    append_bus_message("claude", "Máš u mě rohlík.", now_ms=2000, bus_path=bus_path)
    append_bus_message("astra", "Právě ladím hooky.", now_ms=3000, bus_path=bus_path)

    all_msgs = read_bus_messages(limit=10, bus_path=bus_path)
    assert [m["from"] for m in all_msgs] == ["neon", "claude", "astra"]

    without_neon = read_bus_messages(limit=10, exclude_sender="neon", bus_path=bus_path)
    assert [m["from"] for m in without_neon] == ["claude", "astra"]

    newer = read_bus_messages(limit=10, since_ms=1500, bus_path=bus_path)
    assert [m["from"] for m in newer] == ["claude", "astra"]


def test_consume_unseen_bus_messages_advances_cursor_per_profile(tmp_path: Path) -> None:
    bus_path = tmp_path / "bus.jsonl"
    neon_seen = tmp_path / "neon_seen.json"
    claude_seen = tmp_path / "claude_seen.json"

    append_bus_message("neon", "Moje hláška", now_ms=10_000, bus_path=bus_path)
    append_bus_message("claude", "Rohlík!", now_ms=11_000, bus_path=bus_path)

    neon_note = consume_unseen_bus_messages(
        "neon",
        "conv-1",
        now_ms=12_000,
        bus_path=bus_path,
        seen_path=neon_seen,
    )
    assert neon_note == "[Pet bus] claude: Rohlík!"
    assert (
        consume_unseen_bus_messages(
            "neon",
            "conv-1",
            now_ms=13_000,
            bus_path=bus_path,
            seen_path=neon_seen,
        )
        is None
    )

    claude_note = consume_unseen_bus_messages(
        "claude",
        "conv-2",
        now_ms=12_000,
        bus_path=bus_path,
        seen_path=claude_seen,
    )
    assert claude_note == "[Pet bus] neon: Moje hláška"


def test_hook_preinvocation_injects_unseen_bus_messages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    monkeypatch.setenv(ENV_PROFILE, "neon")
    append_bus_message("astra", "Kabel zapojen.", now_ms=50_000)

    response = handle_hook_event(
        {"hookEventName": "PreInvocation", "conversationId": "conv-bus"},
        now_ms=55_000,
    )
    assert response is not None
    msg = response["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[Pet bus] astra: Kabel zapojen." in msg


def test_mcp_pet_bus_post_and_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    monkeypatch.setenv(ENV_PROFILE, "claude")

    post_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "pet_bus", "arguments": {"action": "post", "text": "Zdravím z rohu!"}},
        }
    )
    post_resp = process_jsonrpc_line(post_req)
    assert post_resp is not None
    assert not post_resp["result"]["isError"]

    read_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "pet_bus", "arguments": {"action": "read", "limit": 5}},
        }
    )
    read_resp = process_jsonrpc_line(read_req)
    assert read_resp is not None
    payload = json.loads(read_resp["result"]["content"][0]["text"])
    assert payload["ok"] is True
    assert len(payload["messages"]) == 1
    assert payload["messages"][0]["from"] == "claude"
    assert payload["messages"][0]["text"] == "Zdravím z rohu!"
