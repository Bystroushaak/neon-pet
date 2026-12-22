"""Tests for the Claude Code hook delivering bus messages and clicks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from neon_pet.bus import append_bus_message
from neon_pet.paths import ENV_DATA_DIR
from neon_pet.paths import get_bus_path
from neon_pet.claude_hook import handle_prompt
from neon_pet.claude_hook import claim_inbox_owner
from neon_pet.claude_hook import has_unseen_pet_message


def test_only_inbox_owner_gets_unseen_messages_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    now = 10_000_000
    for index in range(8):
        append_bus_message("neon", f"zprava {index}", now_ms=now - 100 + index)
    append_bus_message("user", "ahoj kuno", target="astra", kind="chat", now_ms=now - 50)
    append_bus_message("user", "ahoj myvale", target="claude", kind="chat", now_ms=now - 40)
    append_bus_message("claude", "ja sama", now_ms=now - 30)
    assert get_bus_path().is_file()
    (tmp_path / "interactions.jsonl").write_text(
        json.dumps({"at": now - 10, "type": "headpat", "detail": None}) + "\n",
        encoding="utf-8",
    )

    assert handle_prompt({"session_id": "mine"}, now) is None

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "mine")
    claim_inbox_owner()
    assert handle_prompt({"session_id": "other"}, now) is None

    output = handle_prompt({"session_id": "mine"}, now)
    assert output is not None
    context = output["hookSpecificOutput"]["additionalContext"]
    assert all(f"neon -> all: zprava {index}" in context for index in range(8))
    assert "user -> astra: ahoj kuno" in context
    assert "ahoj myvale" not in context
    assert "ja sama" not in context
    assert "[Claude pet]" in context and "headpat" in context

    assert handle_prompt({"session_id": "mine"}, now) is None


def test_only_undelivered_messages_from_other_pets_wake_claude(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "mine")
    claim_inbox_owner()
    now = 10_000_000

    append_bus_message("claude", "ja sama", now_ms=now - 30)
    append_bus_message("user", "ahoj kuno", target="astra", kind="chat", now_ms=now - 20)
    assert not has_unseen_pet_message("mine", now)

    append_bus_message("astra", "slysite me?", now_ms=now - 10)
    assert has_unseen_pet_message("mine", now)

    handle_prompt({"session_id": "mine"}, now)
    assert not has_unseen_pet_message("mine", now)
