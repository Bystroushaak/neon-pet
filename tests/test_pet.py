"""Headless PyQt6 tests for NeonPetWindow state transitions and interactions."""

from __future__ import annotations

import os
import json
from pathlib import Path

import pytest
from PIL import Image
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication

from neon_pet.pet import VALID_POSES
from neon_pet.pet import NeonPetWindow
from neon_pet.pet import strip_take_focus_protocol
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
    assert pet.pose == "headpat"

    pet.handle_command({"cmd": "pose", "pose": "sleepy", "duration_ms": 0})
    pet.handle_pet_click()
    assert pet.pose == "idle"

    lines = (tmp_path / "interactions.jsonl").read_text(encoding="utf-8").splitlines()
    kinds = [json.loads(line)["type"] for line in lines]
    assert kinds == ["headpat", "headpat", "sleepy_tap"]

    pet._perched_on_top = True
    pet.set_pose("idle", duration_ms=0)
    assert pet._resolved_pose_name() == "sitting_2"
    pet.set_pose("working", duration_ms=0)
    assert pet._resolved_pose_name() == "sitting_working"
    pet.set_pose("headpat", duration_ms=0)
    assert pet._resolved_pose_name() == "sitting_headpat"
    pet.set_pose("sleepy", duration_ms=0)
    assert pet._resolved_pose_name() == "sitting_sleepy"
    pet.handle_pet_click()
    assert pet.pose == "sitting_2"
    pet.close()


def test_window_mask_excludes_transparent_padding_and_includes_bubble(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), scale=1.0)

    assert pet.height() <= 120
    assert not pet.mask().contains(QPoint(0, 0))
    sprite_center = pet._sprite_rect().center().toPoint()
    assert pet.mask().contains(sprite_center)

    pet.show()
    pet.move(200, 300)
    qt_app.processEvents()
    pet.handle_command({"cmd": "say", "text": "Hello bubble!", "pose": "talking"})
    assert pet._bubble_window.placement == "above"

    pet.move(200, 0)
    qt_app.processEvents()
    assert pet._bubble_window.placement == "below"

    pet.handle_command({"cmd": "clear"})
    assert not pet._bubble_window.isVisible()
    pet.close()


def test_load_custom_sprite_live_and_persists(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    raw_img = tmp_path / "raw_coffee.png"
    img = Image.new("RGBA", (120, 120), (255, 255, 255, 255))
    for x in range(30, 90):
        for y in range(20, 100):
            img.putpixel((x, y), (90, 40, 160, 255))
    img.save(raw_img)

    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), scale=1.0)
    pet.handle_command(
        {
            "cmd": "load_sprite",
            "name": "coffee",
            "source_path": str(raw_img),
            "text": "Coffee time!",
        }
    )

    assert pet.pose == "coffee"
    assert pet.bubble_text == "Coffee time!"
    saved = tmp_path / "sprites" / "custom" / "coffee.png"
    assert saved.is_file()
    pet.close()


def test_pet_and_bubble_do_not_accept_focus(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), scale=1.0)

    assert bool(pet.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
    assert pet.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert bool(pet._bubble_window.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
    assert pet._bubble_window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    pet.close()


def test_stop_hook_preserves_custom_sprite_pose(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    raw_img = tmp_path / "raw_sad.png"
    img = Image.new("RGBA", (120, 120), (255, 255, 255, 255))
    for x in range(30, 90):
        for y in range(20, 100):
            img.putpixel((x, y), (90, 40, 160, 255))
    img.save(raw_img)

    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), scale=1.0)
    pet.handle_command(
        {
            "cmd": "load_sprite",
            "name": "sad",
            "source_path": str(raw_img),
            "duration_ms": 0,
        }
    )
    assert pet.pose == "sad"

    pet.handle_command({"cmd": "pose", "pose": "idle", "duration_ms": 0, "source": "hook"})
    assert pet.pose == "sad"

    pet.handle_command({"cmd": "pose", "pose": "idle", "duration_ms": 0})
    assert pet.pose == "idle"
    pet.close()


def test_strip_take_focus_protocol_removes_wm_take_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    class FakeResult:
        def __init__(self, returncode: int, stdout: str = "") -> None:
            self.returncode = returncode
            self.stdout = stdout

    def fake_run(cmd: list[str], **_kwargs: object) -> FakeResult:
        calls.append(cmd)
        if "-set" not in cmd:
            return FakeResult(
                0,
                "WM_PROTOCOLS(ATOM): protocols  WM_DELETE_WINDOW, WM_TAKE_FOCUS, _NET_WM_PING\n",
            )
        return FakeResult(0)

    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setattr("neon_pet.pet.shutil.which", lambda _name: "/usr/bin/xprop")
    monkeypatch.setattr("neon_pet.pet.subprocess.run", fake_run)

    strip_take_focus_protocol(0x4200008)

    assert len(calls) == 2
    assert calls[1][-1] == "WM_DELETE_WINDOW,_NET_WM_PING"


def test_claude_profile_uses_isolated_paths_right_perch_and_autonomous_off(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neon_pet.paths import ENV_PROFILE
    from neon_pet.paths import get_data_dir

    monkeypatch.delenv(ENV_DATA_DIR, raising=False)
    monkeypatch.delenv(ENV_PROFILE, raising=False)
    neon_dir = get_data_dir()
    assert neon_dir.name == "neon-pet"

    monkeypatch.setenv(ENV_PROFILE, "claude")
    claude_dir = get_data_dir()
    assert claude_dir != neon_dir
    assert claude_dir.name == "claude"

    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), scale=1.0, profile="claude")
    assert pet.windowTitle() == "Claude Pet"
    assert pet._perch_side == "right"
    assert pet._perch_slot == 1
    assert pet._autonomous_state.mode == "off"
    assert not pet._autonomous_timer.isActive()
    pet.close()


def test_astra_local_autonomy_and_hook_priority(qt_app, tmp_path, monkeypatch):
    from neon_pet import pet as module

    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), profile="astra")
    assert pet._autonomous_state.mode == "quiet"
    assert pet._autonomous_timer.isActive()
    pet.handle_pet_click()
    pet.handle_command({"cmd": "pose", "source": "hook", "pose": "working"})
    assert pet.pose == "headpat"
    pet.set_pose("idle")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(module, "list_current_workspace_windows", lambda: ([], None))
    monkeypatch.setattr(module, "is_window_fullscreen", lambda _: False)
    monkeypatch.setattr(module, "AutonomousTriageWorker", lambda *a, **k: pytest.fail("external triage"))
    pet._tick_autonomous(force=True)
    assert pet.pose == "headpat"
    pet._clear_bubble()
    pet._tick_autonomous(force=True)
    assert pet.pose == "hanging"
    pet.close()


def test_claude_profile_never_starts_autonomous_triage(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEON_PET_DATA_DIR", str(tmp_path / "data"))
    pet = NeonPetWindow(sprites_dir=make_sprite_dir(tmp_path), scale=1.0, profile="claude")
    monkeypatch.setattr(pet, "_tick_autonomous", lambda force=False: pytest.fail("triage"))

    pet.handle_command({"cmd": "autonomous", "mode": "vision"})
    pet.trigger_autonomous_now()

    assert pet._autonomous_state.mode == "off"
    assert not pet._autonomous_timer.isActive()
    pet.close()
