"""Scripted Sumomo-style dancing and notification subroutines for Neon Pet."""

from __future__ import annotations

from dataclasses import dataclass

SUBROUTINE_NAMES = ("dance", "rave", "celebrate", "alarm", "mail")


@dataclass(frozen=True)
class SubroutineStep:
    """Single timed choreography step combining pose, offset, hop, and optional speech."""

    pose: str
    duration_ms: int
    dx: int = 0
    dy: int = 0
    hop: bool = False
    text: str | None = None


def build_subroutine(name: str, text: str = "") -> list[SubroutineStep]:
    """
    Build a sequence of choreography steps for a named built-in subroutine.

    Args:
        name: Built-in subroutine name (`dance`, `celebrate`, `alarm`, `mail`).
        text: Optional speech bubble text attached to the routine.

    Returns:
        Ordered list of SubroutineStep records ending back at the home offset.

    Raises:
        ValueError: When `name` is not a known subroutine.
    """
    if name == "dance":
        return _dance_steps(text)

    if name == "rave":
        return _rave_steps(text)

    if name == "celebrate":
        return _celebrate_steps(text)

    if name == "alarm":
        return _alarm_steps(text)

    if name == "mail":
        return _mail_steps(text)

    raise ValueError(f"unknown subroutine: {name!r}")


def parse_custom_steps(raw_steps: object) -> list[SubroutineStep]:
    """
    Parse a JSON list of ad-hoc subroutine step dicts.

    Args:
        raw_steps: Untrusted JSON payload value expected to be a list of dicts.

    Returns:
        Validated list of SubroutineStep instances.

    Raises:
        ValueError: When the list is empty or malformed.
    """
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError("custom subroutine steps must be a non-empty list")

    steps: list[SubroutineStep] = []
    for entry in raw_steps:
        if not isinstance(entry, dict):
            raise ValueError("each subroutine step must be a JSON object")

        pose = str(entry.get("pose", "idle"))
        duration_ms = max(80, int(entry.get("duration_ms", 400)))
        dx = int(entry.get("dx", 0))
        dy = int(entry.get("dy", 0))
        hop = bool(entry.get("hop", False))
        raw_text = entry.get("text")
        step_text = str(raw_text) if raw_text is not None else None
        steps.append(
            SubroutineStep(
                pose=pose,
                duration_ms=duration_ms,
                dx=dx,
                dy=dy,
                hop=hop,
                text=step_text,
            )
        )
    return steps


def _dance_steps(text: str) -> list[SubroutineStep]:
    bubble = text or "Dancing subroutine online! ♪"
    return [
        SubroutineStep("dance_left", 420, dx=-14, text=bubble),
        SubroutineStep("dance_right", 420, dx=14),
        SubroutineStep("dance_left", 420, dx=-14),
        SubroutineStep("dance_right", 420, dx=14),
        SubroutineStep("dance_jump", 460, dx=0, dy=-12, hop=True),
        SubroutineStep("dance_left", 380, dx=-10),
        SubroutineStep("dance_right", 380, dx=10),
        SubroutineStep("dance_jump", 460, dx=0, dy=-12, hop=True),
        SubroutineStep("dance_cheer", 1400, dx=0, dy=0),
    ]


def _rave_steps(text: str) -> list[SubroutineStep]:
    bubble = text or "Tomorrow is a helluva day! ♪"
    offsets = (-6, -10, -4, 4, 10, 6, 0, -4)
    steps: list[SubroutineStep] = []
    for cycle in range(3):
        for idx in range(8):
            step_text = bubble if (cycle == 0 and idx == 0) else None
            steps.append(
                SubroutineStep(
                    f"rave_{idx + 1}",
                    160,
                    dx=offsets[idx],
                    dy=-4 if idx in (2, 6) else 0,
                    text=step_text,
                )
            )
    steps.append(SubroutineStep("dance_cheer", 900, dx=0, dy=0))
    return steps


def _celebrate_steps(text: str) -> list[SubroutineStep]:
    bubble = text or "Nice! Green across the board. ✨"
    return [
        SubroutineStep("dance_jump", 420, dy=-10, hop=True, text=bubble),
        SubroutineStep("dance_left", 360, dx=-10),
        SubroutineStep("dance_right", 360, dx=10),
        SubroutineStep("dance_cheer", 1600, dx=0, dy=0),
    ]


def _alarm_steps(text: str) -> list[SubroutineStep]:
    bubble = text or "Hey! Time's up! ♪"
    return [
        SubroutineStep("dance_jump", 360, dy=-12, hop=True, text=bubble),
        SubroutineStep("dance_left", 320, dx=-16),
        SubroutineStep("dance_right", 320, dx=16),
        SubroutineStep("dance_jump", 360, dy=-12, hop=True),
        SubroutineStep("dance_left", 320, dx=-16),
        SubroutineStep("dance_right", 320, dx=16),
        SubroutineStep("dance_cheer", 1400, dx=0, dy=0),
    ]


def _mail_steps(text: str) -> list[SubroutineStep]:
    bubble = text or "Incoming message! ♪"
    return [
        SubroutineStep("dance_jump", 380, dy=-8, hop=True, text=bubble),
        SubroutineStep("talking", 1400, dx=0, dy=0),
        SubroutineStep("dance_cheer", 900, dx=0, dy=0),
    ]
