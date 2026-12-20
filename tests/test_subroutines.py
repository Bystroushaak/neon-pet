"""Tests for built-in and custom choreography subroutines."""

from __future__ import annotations

import pytest

from neon_pet.subroutines import SUBROUTINE_NAMES
from neon_pet.subroutines import build_subroutine
from neon_pet.subroutines import parse_custom_steps


@pytest.mark.parametrize("name", SUBROUTINE_NAMES)
def test_builtin_subroutines_end_at_home_offset(name: str) -> None:
    steps = build_subroutine(name, text="Custom note")
    assert len(steps) >= 3
    assert steps[0].text == "Custom note"
    assert steps[-1].dx == 0
    assert steps[-1].dy == 0


def test_unknown_subroutine_raises() -> None:
    with pytest.raises(ValueError, match="unknown subroutine"):
        build_subroutine("backflip")


def test_parse_custom_steps_validates_and_clamps_duration() -> None:
    steps = parse_custom_steps(
        [
            {"pose": "dance_left", "duration_ms": 20, "dx": -10, "hop": True, "text": "Go!"},
            {"pose": "dance_cheer", "duration_ms": 500},
        ]
    )
    assert len(steps) == 2
    assert steps[0].duration_ms == 80
    assert steps[0].dx == -10
    assert steps[0].hop is True
    assert steps[0].text == "Go!"
    assert steps[1].text is None


def test_parse_custom_steps_rejects_empty() -> None:
    with pytest.raises(ValueError):
        parse_custom_steps([])
