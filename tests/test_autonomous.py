"""Tests for the two-layer autonomous loop (debounce, backoff, triage parsing, and pet integration)."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime

import pytest
from PIL import Image
from PyQt6.QtWidgets import QApplication

from neon_pet.pet import VALID_POSES
from neon_pet.pet import NeonPetWindow
from neon_pet.paths import ENV_DATA_DIR
from neon_pet.autonomous import TriageDecision
from neon_pet.autonomous import AutonomousState
from neon_pet.autonomous import parse_triage_decision


def _make_sprite_dir(tmp_path: Path) -> Path:
    sprites_dir = tmp_path / "sprites"
    sprites_dir.mkdir(parents=True, exist_ok=True)
    for pose in VALID_POSES:
        img = Image.new("RGBA", (80, 120), (80, 40, 120, 255))
        img.save(sprites_dir / f"{pose}.png")
    return sprites_dir


def test_autonomous_state_debounce_and_fullscreen_gate() -> None:
    state = AutonomousState(mode="quiet", debounce_seconds=20.0, cooldowns=(60, 120, 240))
    state.observe_window("Mozilla Firefox", now=100.0)

    assert not state.should_trigger(110.0, is_fullscreen=False, is_agent_busy=False)
    assert not state.should_trigger(125.0, is_fullscreen=True, is_agent_busy=False)
    assert not state.should_trigger(125.0, is_fullscreen=False, is_agent_busy=True)
    assert state.should_trigger(125.0, is_fullscreen=False, is_agent_busy=False)


def test_autonomous_state_backoff_and_interaction_reset() -> None:
    state = AutonomousState(mode="quiet", debounce_seconds=10.0, cooldowns=(60, 180, 600))
    state.observe_window("Terminal", now=0.0)
    assert state.should_trigger(15.0, is_fullscreen=False, is_agent_busy=False)

    state.mark_triaged(15.0, TriageDecision(action="SAY", pose="talking", text="Hi!"))
    assert state.ignored_count == 1
    assert state.current_cooldown_seconds() == 180

    state.observe_window("Firefox", now=50.0)
    assert not state.should_trigger(100.0, is_fullscreen=False, is_agent_busy=False)
    assert state.should_trigger(200.0, is_fullscreen=False, is_agent_busy=False)

    state.record_user_interaction("headpat", now=205.0)
    assert state.ignored_count == 0
    assert state.current_cooldown_seconds() == 60


def test_autonomous_state_tracks_recent_remarks() -> None:
    state = AutonomousState(mode="quiet")
    state.mark_triaged(10.0, TriageDecision(action="SAY", pose="talking", text="Hi!"))
    state.mark_triaged(20.0, TriageDecision(action="SKIP"))
    state.mark_triaged(25.0, TriageDecision(action="SUBROUTINE", subroutine="rave", text="Jedem!"))
    state.mark_triaged(30.0, TriageDecision(action="SAY", pose="talking", text="Třetí"))
    state.mark_triaged(35.0, TriageDecision(action="SAY", pose="talking", text="Čtvrtá"))
    assert [r["text"] for r in state.recent_remarks()] == ["Jedem!", "Třetí", "Čtvrtá"]


def test_interaction_before_first_triage_does_not_arm_cooldown() -> None:
    state = AutonomousState(mode="quiet", debounce_seconds=20.0, cooldowns=(480, 1200, 2700))
    state.record_user_interaction("headpat", now=5.0)
    state.observe_window("Firefox", now=10.0)
    assert state.should_trigger(35.0, is_fullscreen=False, is_agent_busy=False)


def test_autonomous_state_off_mode_never_triggers() -> None:
    state = AutonomousState(mode="off", debounce_seconds=1.0)
    state.observe_window("IRC", now=0.0)
    assert not state.should_trigger(100.0, is_fullscreen=False, is_agent_busy=False)


def test_parse_triage_decision_variants() -> None:
    assert parse_triage_decision('{"action": "SKIP"}') == TriageDecision(action="SKIP")
    assert parse_triage_decision('```json\n{"action": "POSE", "pose": "sleepy"}\n```') == TriageDecision(
        action="POSE",
        pose="sleepy",
    )
    assert parse_triage_decision(
        '{"action": "SAY", "pose": "talking", "text": "Pozdě v noci!"}'
    ) == TriageDecision(action="SAY", pose="talking", text="Pozdě v noci!")
    assert parse_triage_decision('{"action": "SAY", "text": ""}') == TriageDecision(action="SKIP")
    assert parse_triage_decision(
        '{"action": "SUBROUTINE", "subroutine": "celebrate", "text": "Zelený testy!"}'
    ) == TriageDecision(action="SUBROUTINE", subroutine="celebrate", text="Zelený testy!")
    assert parse_triage_decision(
        '{"action": "SUBROUTINE", "subroutine": "nonexistent"}'
    ) == TriageDecision(action="SKIP")
    assert parse_triage_decision("not json at all") == TriageDecision(action="SKIP")


def test_autonomous_context_includes_window_history() -> None:
    state = AutonomousState(mode="quiet")
    state.observe_window("IRC", now=10.0)
    state.observe_window("GitHub", now=50.0)
    ctx = state.build_context(80.0, datetime(2026, 12, 22, 1, 45))

    assert ctx["local_time"] == "01:45"
    assert ctx["active_window"] == "GitHub"
    assert ctx["previous_windows"] == ["IRC"]
    assert ctx["seconds_on_active_window"] == 30


def test_pet_window_handles_autonomous_decisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    app = QApplication.instance() or QApplication([])
    pet = NeonPetWindow(sprites_dir=_make_sprite_dir(tmp_path), scale=1.0)

    pet.handle_command({"cmd": "autonomous", "mode": "vision"})
    assert pet._autonomous_state.mode == "vision"

    pet._on_autonomous_decided(TriageDecision(action="POSE", pose="sleepy"))
    assert pet.pose == "sleepy"

    pet._on_autonomous_decided(TriageDecision(action="SAY", pose="talking", text="Ahoj z plochy!"))
    assert pet.bubble_text == "Ahoj z plochy!"
    assert pet.pose == "talking"

    pet._on_autonomous_decided(
        TriageDecision(action="SUBROUTINE", subroutine="celebrate", text="Jede to!")
    )
    assert bool(pet._subroutine_steps)
    assert pet.bubble_text == "Jede to!"
    pet.close()
    app.processEvents()


def test_triple_click_cancels_double_click_chat_and_triggers_autonomous(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    app = QApplication.instance() or QApplication([])
    pet = NeonPetWindow(sprites_dir=_make_sprite_dir(tmp_path), scale=1.0)

    triggered: list[bool] = []
    monkeypatch.setattr(pet, "trigger_autonomous_now", lambda: triggered.append(True))

    class FakeMouseEvent:
        def __init__(self, button) -> None:
            self._button = button

        def button(self):
            return self._button

        def position(self):
            from PyQt6.QtCore import QPointF

            return QPointF(20.0, 20.0)

        def globalPosition(self):
            from PyQt6.QtCore import QPointF

            return QPointF(100.0, 100.0)

    from PyQt6.QtCore import Qt

    pet.mouseDoubleClickEvent(FakeMouseEvent(Qt.MouseButton.LeftButton))
    assert pet._double_click_timer.isActive()

    pet.mousePressEvent(FakeMouseEvent(Qt.MouseButton.LeftButton))
    assert not pet._double_click_timer.isActive()
    assert triggered == [True]

    pet.mousePressEvent(FakeMouseEvent(Qt.MouseButton.MiddleButton))
    assert triggered == [True, True]
    pet.close()
    app.processEvents()


def test_astra_local_reactions_and_vision_identity():
    from neon_pet.autonomous import astra_reaction, build_triage_prompt

    state = AutonomousState()
    state.observe_window("Codex", 10)
    when = datetime(2026, 12, 22, 14)
    assert astra_reaction(state.build_context(40, when)).pose == "thinking"
    assert astra_reaction(state.build_context(500, when)).pose == "hanging"
    assert astra_reaction(state.build_context(40, when.replace(hour=1))).pose == "sleepy"
    state.record_user_interaction("headpat", 45)
    context = state.build_context(50, when)
    reaction = astra_reaction(context)
    assert reaction.action == "SAY" and reaction.pose == "headpat"
    state.mark_triaged(50, reaction)
    state.record_user_interaction("headpat", 60)
    assert astra_reaction(state.build_context(70, when)).action == "POSE"
    assert "You are Astra" in build_triage_prompt(context, [], profile="astra")
    assert "You are Neon" in build_triage_prompt(context, [])
