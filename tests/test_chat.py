"""Tests for mini-chat prompt building, agy JSON parsing, and popup submission."""

from __future__ import annotations

import os
import json
import threading
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from neon_pet.paths import ENV_DATA_DIR
from neon_pet.chat import PetChatPopup
from neon_pet.chat import build_agy_command
from neon_pet.chat import format_pet_prompt
from neon_pet.chat import build_summary_command
from neon_pet.chat import try_deliver_to_inbox
from neon_pet.chat import parse_agy_json_output
from neon_pet.chat import wait_for_inbox_message
from neon_pet.chat import load_chat_conversation_id
from neon_pet.chat import save_chat_conversation_id
from neon_pet.chat import clear_chat_conversation_id
from neon_pet.chat import resolve_target_conversation_id


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    """Create or reuse a headless QApplication for widget tests."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_build_agy_command_and_prompt_formatting(tmp_path: Path) -> None:
    shot = tmp_path / "screen-1.png"
    prompt = format_pet_prompt("What is on screen?", screenshot_path=shot)
    assert str(shot) in prompt
    assert "What is on screen?" in prompt

    prompt_with_summary = format_pet_prompt(
        "What is on screen?",
        screenshot_path=shot,
        screen_summary="Terminal showing pytest green.",
        recent_pet_remarks=[{"at": 1000, "text": "Pracuješ?"}],
    )
    assert "Terminal showing pytest green." in prompt_with_summary
    assert "Pracuješ?" in prompt_with_summary
    assert str(shot) in prompt_with_summary

    summary_cmd = build_summary_command(shot)
    assert "--model" in summary_cmd
    assert str(shot) in summary_cmd[-1]

    cmd_new = build_agy_command(prompt, None)
    assert "--resume" not in cmd_new
    assert cmd_new[-2:] == ["-p", prompt]

    cmd_resume = build_agy_command(prompt, "conv-123")
    assert "--resume" in cmd_resume
    assert "conv-123" in cmd_resume


def test_parse_agy_json_output() -> None:
    raw = "warning line\n" + json.dumps(
        {
            "conversation_id": "conv-abc",
            "status": "OK",
            "response": "All clear!",
            "error": "",
        }
    )
    reply, conv_id = parse_agy_json_output(raw)
    assert reply == "All clear!"
    assert conv_id == "conv-abc"

    err_raw = json.dumps({"status": "ERROR", "response": "", "error": "boom"})
    with pytest.raises(RuntimeError, match="boom"):
        parse_agy_json_output(err_raw)


def test_chat_session_persistence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    assert load_chat_conversation_id() is None

    save_chat_conversation_id("conv-42")
    assert load_chat_conversation_id() == "conv-42"

    clear_chat_conversation_id()
    assert load_chat_conversation_id() is None


def test_resolve_target_conversation_prefers_active_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    save_chat_conversation_id("fallback-conv")
    assert resolve_target_conversation_id() == ("fallback-conv", False)

    (tmp_path / "active_conversation.json").write_text(
        json.dumps({"conversation_id": "live-conv", "at": 1234}),
        encoding="utf-8",
    )
    assert resolve_target_conversation_id() == ("live-conv", True)


def test_live_inbox_roundtrip(tmp_path: Path) -> None:
    sock_path = tmp_path / "chat_inbox.sock"
    assert not try_deliver_to_inbox("nobody listening", socket_path=sock_path)

    received: list[dict[str, object]] = []
    ready = threading.Event()

    def listen() -> None:
        ready.set()
        received.append(wait_for_inbox_message(socket_path=sock_path))

    thread = threading.Thread(target=listen, daemon=True)
    thread.start()
    ready.wait(timeout=1.0)

    delivered = False
    for _ in range(20):
        if sock_path.exists():
            delivered = try_deliver_to_inbox(
                "Hey from pet",
                screenshot_path=tmp_path / "shot.png",
                screen_summary="Firefox with docs.",
                recent_pet_remarks=[{"at": 1000, "text": "Co hledáš?"}],
                socket_path=sock_path,
            )
            if delivered:
                break
        threading.Event().wait(0.02)

    thread.join(timeout=2.0)
    assert delivered
    assert len(received) == 1
    assert received[0]["message"] == "Hey from pet"
    assert received[0]["screenshot"] == str(tmp_path / "shot.png")
    assert received[0]["screen_summary"] == "Firefox with docs."
    assert received[0]["recent_pet_remarks"] == [{"at": 1000, "text": "Co hledáš?"}]


def test_chat_popup_emits_submitted(qt_app: QApplication) -> None:
    popup = PetChatPopup()
    captured: list[tuple[str, bool]] = []
    popup.submitted.connect(lambda text, shot: captured.append((text, shot)))

    assert popup._screen_btn.isChecked()
    popup._input.setText("Check this")
    popup._submit()

    assert captured == [("Check this", True)]
    assert popup._input.text() == ""
    assert popup._screen_btn.isChecked()
    popup.close()
