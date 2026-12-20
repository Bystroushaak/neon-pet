"""Headless PyQt6 tests for NeonPetWindow state transitions and interactions."""

from __future__ import annotations

import os
import json
from pathlib import Path

import pytest
from PIL import Image
from PyQt6.QtWidgets import QApplication

from neon_pet.pet import VALID_POSES
from neon_pet.pet import NeonPetWindow
from neon_pet.paths import ENV_DATA_DIR


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    """Create or reuse a headless QApplication for widget tests."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def make_sprite_dir(base: Path) -> Path:
    """Create minimal valid RGBA PNG sprites for every pose."""
    sprites_dir = base / "sprites"
    sprites_dir.mkdir(parents=True, exist_ok=True)
    for pose in VALID_POSES:
        img = Image.new("RGBA", (64, 96), (80, 80, 120, 255))
        img.save(sprites_dir / f"{pose}.png")
    return sprites_dir


def test_pet_commands_and_click_interactions(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), scale=1.0)

    pet.handle_command({"cmd": "say", "text": "Hello!", "pose": "talking", "duration_ms": 5000})
    assert pet.pose == "talking"
    assert pet.bubble_text == "Hello!"

    pet.handle_command({"cmd": "pose", "pose": "idle", "duration_ms": 0})
    assert pet.pose == "talking"

    pet.handle_command({"cmd": "subroutine", "name": "dance", "text": "Party!"})
    assert pet.is_running_subroutine
    assert pet.pose == "dance_left"
    assert pet.bubble_text == "Party!"

    pet.handle_command({"cmd": "pose", "pose": "thinking", "duration_ms": 5000, "source": "hook"})
    assert pet.is_running_subroutine
    assert pet.pose == "dance_left"

    pet.handle_command({"cmd": "clear"})
    assert pet.bubble_text == ""

    pet.handle_command({"cmd": "pose", "pose": "idle", "duration_ms": 0})
    pet.handle_pet_click()
    assert pet.pose == "headpat"

    pet.handle_command({"cmd": "pose", "pose": "working", "duration_ms": 0})
    pet.handle_pet_click()
    assert pet.pose == "working"

    pet.handle_command({"cmd": "pose", "pose": "sleepy", "duration_ms": 0})
    pet.handle_pet_click()
    assert pet.pose == "idle"

    lines = (tmp_path / "interactions.jsonl").read_text(encoding="utf-8").splitlines()
    kinds = [json.loads(line)["type"] for line in lines]
    assert kinds == ["headpat", "poke", "sleepy_tap"]
    pet.close()
