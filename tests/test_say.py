"""Tests for the pet-say CLI payload builder and Unix socket client."""

from __future__ import annotations

import json
import socket
import argparse
import threading
from pathlib import Path

import pytest

from neon_pet.say import build_payload
from neon_pet.say import send_command


def make_args(**overrides: object) -> argparse.Namespace:
    """Create a default CLI Namespace with optional field overrides."""
    defaults: dict[str, object] = {
        "text": [],
        "pose": "",
        "duration_ms": 0,
        "subroutine": "",
        "goto": "",
        "clear": False,
        "quit": False,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def test_build_payload_say_defaults() -> None:
    payload = build_payload(make_args(text=["hello", "world"]))
    assert payload == {"cmd": "say", "text": "hello world", "pose": "talking"}


def test_build_payload_say_with_pose_and_duration() -> None:
    payload = build_payload(make_args(text=["thinking"], pose="thinking", duration_ms=5000))
    assert payload == {
        "cmd": "say",
        "text": "thinking",
        "pose": "thinking",
        "duration_ms": 5000,
    }


def test_build_payload_pose_only() -> None:
    payload = build_payload(make_args(pose="working", duration_ms=10000))
    assert payload == {"cmd": "pose", "pose": "working", "duration_ms": 10000}


def test_build_payload_clear_and_quit() -> None:
    assert build_payload(make_args(clear=True)) == {"cmd": "clear"}
    assert build_payload(make_args(quit=True)) == {"cmd": "quit"}


def test_build_payload_empty_raises() -> None:
    with pytest.raises(ValueError):
        build_payload(make_args())


def test_send_command_roundtrip(tmp_path: Path) -> None:
    sock_path = tmp_path / "pet.sock"
    received: list[dict[str, object]] = []

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(1)

    def accept_one() -> None:
        conn, _ = server.accept()
        with conn:
            data = conn.recv(4096).decode("utf-8").strip()
            received.append(json.loads(data))
        server.close()

    thread = threading.Thread(target=accept_one, daemon=True)
    thread.start()

    send_command({"cmd": "say", "text": "meow", "pose": "talking"}, socket_path=sock_path)
    thread.join(timeout=2.0)

    assert received == [{"cmd": "say", "text": "meow", "pose": "talking"}]


def test_send_command_missing_socket_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="pet socket not found"):
        send_command({"cmd": "clear"}, socket_path=tmp_path / "missing.sock")
