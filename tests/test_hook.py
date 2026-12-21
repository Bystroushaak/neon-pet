"""Tests for Antigravity lifecycle hook handling and interaction deduplication."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from neon_pet.hook import MAX_LOG_LINES
from neon_pet.hook import MAX_EVENT_AGE_MS
from neon_pet.hook import TRIMMED_LOG_LINES
from neon_pet.hook import handle_hook_event
from neon_pet.hook import consume_interactions
from neon_pet.paths import ENV_DATA_DIR


def write_events(data_dir: Path, events: list[dict[str, object]]) -> None:
    """Write JSONL interaction records into a test data directory."""
    lines = [json.dumps(event) for event in events]
    (data_dir / "interactions.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_consume_interactions_deduplicates_per_conversation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    now = 1_700_000_000_000
    write_events(
        tmp_path,
        [
            {"at": now - 5000, "type": "headpat", "detail": None},
            {"at": now - 2000, "type": "headpat", "detail": None},
            {"at": now - 1000, "type": "poke", "detail": "working"},
        ],
    )

    first = consume_interactions("conv-a", now)
    second = consume_interactions("conv-a", now + 1000)
    other_conv = consume_interactions("conv-b", now + 1000)

    assert first == "[Neon pet] Interactions since last turn: headpat (2x), poke while working."
    assert second is None
    assert other_conv == first


def test_consume_interactions_ignores_stale_events(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    now = 1_700_000_000_000
    write_events(
        tmp_path,
        [
            {"at": now - MAX_EVENT_AGE_MS - 1000, "type": "headpat", "detail": None},
        ],
    )

    assert consume_interactions("conv-a", now) is None


def test_consume_interactions_trims_long_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    now = 1_700_000_000_000
    events = [
        {"at": now - (MAX_LOG_LINES + 10 - idx) * 100, "type": "headpat", "detail": None}
        for idx in range(MAX_LOG_LINES + 10)
    ]
    write_events(tmp_path, events)

    note = consume_interactions("conv-a", now)
    remaining = (tmp_path / "interactions.jsonl").read_text(encoding="utf-8").splitlines()

    assert note is not None
    assert len(remaining) == TRIMMED_LOG_LINES


def test_handle_hook_event_sends_poses_and_injects_on_pre_invocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    sock_path = tmp_path / "pet.sock"
    received: list[dict[str, object]] = []

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(4)

    def accept_three() -> None:
        for _ in range(3):
            conn, _ = server.accept()
            with conn:
                data = conn.recv(4096).decode("utf-8").strip()
                received.append(json.loads(data))
        server.close()

    thread = threading.Thread(target=accept_three, daemon=True)
    thread.start()

    now = 1_700_000_000_000
    write_events(tmp_path, [{"at": now - 500, "type": "sleepy_tap", "detail": None}])

    pre_inv = handle_hook_event(
        {"hookEventName": "PreInvocation", "conversationId": "c1"},
        now,
    )
    pre_tool = handle_hook_event(
        {"hookEventName": "PreToolUse", "conversationId": "c1"},
        now + 100,
    )
    stop_res = handle_hook_event(
        {"hookEventName": "Stop", "conversationId": "c1"},
        now + 200,
    )
    thread.join(timeout=2.0)

    assert pre_inv == {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "[Neon pet] Interactions since last turn: sleepy tap."
                }
            }
        ]
    }
    assert pre_tool is None
    assert stop_res is None
    assert [msg["pose"] for msg in received] == ["thinking", "working", "idle"]
    active = json.loads((tmp_path / "active_conversation.json").read_text(encoding="utf-8"))
    assert active["conversation_id"] == "c1"


def test_pre_tool_use_ignores_pet_say_mcp_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    sock_path = tmp_path / "pet.sock"
    received: list[dict[str, object]] = []

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(2)
    server.settimeout(0.2)

    def accept_any() -> None:
        try:
            conn, _ = server.accept()
            with conn:
                data = conn.recv(4096).decode("utf-8").strip()
                received.append(json.loads(data))
        except TimeoutError:
            pass
        finally:
            server.close()

    thread = threading.Thread(target=accept_any, daemon=True)
    thread.start()

    now = 1_700_000_000_000
    assert (
        handle_hook_event(
            {
                "hookEventName": "PreToolUse",
                "toolName": "call_mcp_tool",
                "toolInput": {"ServerName": "neon-pet", "ToolName": "pet_say"},
            },
            now,
        )
        is None
    )
    assert (
        handle_hook_event(
            {"hookEventName": "PreToolUse", "toolName": "pet_say"},
            now + 10,
        )
        is None
    )
    thread.join(timeout=1.0)
    assert received == []
