"""Two-layer autonomous observation and low-cost SKIP-gated triage for Neon Pet."""

from __future__ import annotations

import os
import re
import json
import time
import shutil
import subprocess
from pathlib import Path
from datetime import datetime
from collections import deque
from dataclasses import dataclass

from PyQt6.QtCore import QThread
from PyQt6.QtCore import pyqtSignal

from neon_pet.bus import read_bus_messages
from neon_pet.chat import parse_agy_json_output
from neon_pet.windows import run_x11_cmd
from neon_pet.subroutines import SUBROUTINE_NAMES

AUTONOMOUS_MODES = ("off", "quiet", "vision")
DEFAULT_TRIAGE_MODEL = "Gemini Hydrogen (Low)"
DEBOUNCE_SECONDS = 20.0
POLL_INTERVAL_MS = 5000
TRIAGE_TIMEOUT_SECONDS = 45
BACKOFF_COOLDOWN_SECONDS = (4 * 60, 12 * 60, 30 * 60)
MAX_RECENT_TITLES = 6
MAX_RECENT_INTERACTIONS = 5
MAX_RECENT_REMARKS = 3


@dataclass(frozen=True)
class TriageDecision:
    """Result returned by the Layer 2 autonomous triage model."""

    action: str
    pose: str | None = None
    text: str | None = None
    subroutine: str | None = None


def is_window_fullscreen(window_id: int | None) -> bool:
    """Return True when the given X11 window currently has `_NET_WM_STATE_FULLSCREEN`."""
    if window_id is None or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False

    if not shutil.which("xprop"):
        return False

    out = run_x11_cmd(["xprop", "-id", hex(window_id), "_NET_WM_STATE"])
    return "_NET_WM_STATE_FULLSCREEN" in out


class AutonomousState:
    """Layer 1 local signal collector, debouncer, and exponential-backoff gate (0 tokens)."""

    def __init__(
        self,
        mode: str = "quiet",
        debounce_seconds: float = DEBOUNCE_SECONDS,
        cooldowns: tuple[int, ...] = BACKOFF_COOLDOWN_SECONDS,
    ) -> None:
        self._mode = mode if mode in AUTONOMOUS_MODES else "quiet"
        self._debounce_seconds = debounce_seconds
        self._cooldowns = cooldowns
        self._current_title = ""
        self._title_since = 0.0
        self._recent_titles: deque[str] = deque(maxlen=MAX_RECENT_TITLES)
        self._recent_interactions: deque[str] = deque(maxlen=MAX_RECENT_INTERACTIONS)
        self._recent_remarks: deque[dict[str, object]] = deque(maxlen=MAX_RECENT_REMARKS)
        self._has_fresh_interaction = False
        self._last_triage_at = 0.0
        self._last_triaged_title = ""
        self._last_say_at: float | None = None
        self._ignored_count = 0

    @property
    def mode(self) -> str:
        """Current autonomous mode (`off`, `quiet`, or `vision`)."""
        return self._mode

    @property
    def ignored_count(self) -> int:
        """Number of consecutive autonomous remarks without a subsequent user interaction."""
        return self._ignored_count

    def set_mode(self, mode: str) -> None:
        """Switch autonomous mode (`off`, `quiet`, or `vision`)."""
        if mode in AUTONOMOUS_MODES:
            self._mode = mode

    def current_cooldown_seconds(self) -> int:
        """Return active cooldown duration based on consecutive ignored remarks."""
        idx = min(self._ignored_count, len(self._cooldowns) - 1)
        return self._cooldowns[idx]

    def observe_window(self, title: str, now: float) -> None:
        """Record the currently focused window title and track how long it stayed focused."""
        cleaned = title.strip()
        if not cleaned or cleaned == self._current_title:
            return

        if self._current_title and (
            not self._recent_titles or self._recent_titles[-1] != self._current_title
        ):
            self._recent_titles.append(self._current_title)
        self._current_title = cleaned
        self._title_since = now

    def record_user_interaction(self, kind: str, now: float) -> None:
        """Reset backoff when the user pets or chats with Neon."""
        del now
        self._ignored_count = 0
        self._recent_interactions.append(kind)
        self._has_fresh_interaction = True

    def should_trigger(
        self,
        now: float,
        *,
        is_fullscreen: bool,
        is_agent_busy: bool,
    ) -> bool:
        """Return True when Layer 1 signals justify calling the Layer 2 triage gate."""
        if self._mode == "off" or is_fullscreen or is_agent_busy:
            return False

        if not self._current_title:
            return False

        if (now - self._title_since) < self._debounce_seconds:
            return False

        cooldown = self.current_cooldown_seconds()
        if self._last_triage_at > 0.0 and (now - self._last_triage_at) < cooldown:
            return False

        title_changed = self._current_title != self._last_triaged_title
        long_same_window = self._last_triage_at > 0.0 and (now - self._last_triage_at) >= cooldown * 2
        return title_changed or long_same_window or self._has_fresh_interaction

    def build_context(self, now: float, now_dt: datetime) -> dict[str, object]:
        """Build a compact JSON-serializable observation payload for Layer 2 triage."""
        minutes_since_say = (
            round((now - self._last_say_at) / 60.0, 1) if self._last_say_at is not None else None
        )
        return {
            "local_time": now_dt.strftime("%H:%M"),
            "weekday": now_dt.strftime("%A"),
            "active_window": self._current_title,
            "previous_windows": list(self._recent_titles),
            "seconds_on_active_window": int(max(0.0, now - self._title_since)),
            "minutes_since_last_remark": minutes_since_say,
            "recent_interactions": list(self._recent_interactions),
            "recent_bus": [
                f"{m.get('from', '?')}: {m.get('text', '')}"
                for m in read_bus_messages(limit=4)
            ],
        }

    def recent_remarks(self) -> list[dict[str, object]]:
        """Return recent autonomous bubble texts so mini-chat replies have context."""
        return list(self._recent_remarks)

    def mark_triaged(self, now: float, decision: TriageDecision) -> None:
        """Update timers and backoff counters after a Layer 2 triage completes."""
        self._last_triage_at = now
        self._last_triaged_title = self._current_title
        self._has_fresh_interaction = False
        self._recent_interactions.clear()

        if decision.text:
            self._recent_remarks.append(
                {
                    "at": int(time.time() * 1000),
                    "text": decision.text,
                }
            )

        if decision.action == "SAY":
            self._last_say_at = now
            self._ignored_count += 1


def astra_reaction(context: dict[str, object], *, force: bool = False) -> TriageDecision:
    """Choose a brief local reaction without forwarding desktop data to a model."""
    if "headpat" in context["recent_interactions"]:
        if context["minutes_since_last_remark"] is None or context["minutes_since_last_remark"] >= 15:
            return TriageDecision("SAY", pose="headpat", text="Ještě kousek za uchem…")
        return TriageDecision("POSE", pose="headpat")
    if force:
        return TriageDecision("SAY", pose="hanging", text="Odsud to vypadá úplně jinak.")
    if int(context["local_time"][:2]) < 6:
        return TriageDecision("POSE", pose="sleepy")
    if context["seconds_on_active_window"] >= 480:
        return TriageDecision("POSE", pose="hanging")
    if re.search(r"terminal|codex|pycharm|vscode|vim|konsole", context["active_window"], re.I):
        return TriageDecision("POSE", pose="thinking")
    return TriageDecision("SKIP")


def build_triage_prompt(
    context: dict[str, object],
    available_poses: list[str],
    screenshot_path: Path | None = None,
    profile: str = "neon",
) -> str:
    """Build the Layer 2 triage prompt supporting SKIP, POSE, SAY, and SUBROUTINE."""
    poses_str = ", ".join(available_poses)
    routines_str = ", ".join(r for r in SUBROUTINE_NAMES if r not in ("alarm", "mail"))
    vision_note = ""
    if screenshot_path is not None:
        vision_note = (
            f"\nA live screenshot of the desktop is at {screenshot_path}. "
            "Inspect it with read_file and react specifically to what the user is actually doing "
            "(code, tests passing/failing, music/video, Reddit, IRC, art, etc.)."
        )

    identity = (
        "You are Astra, a curious stone marten with a teal hoodie and a fondness for Ethernet "
        "cables. Prefer quiet gestures and occasional dry Czech observations."
        if profile == "astra" else "You are Neon, a lively X11 desktop pet (chibi cyberpunk cat-girl)"
    )
    return (
        f"{identity} You are hanging out on your "
        "user's desktop. Decide whether to stay quiet or react to what she is currently doing.\n\n"
        "Guidelines:\n"
        "- Return SKIP when nothing interesting changed (roughly half the time in quiet mode, "
        "less often when a screenshot shows something fun or specific to react to).\n"
        "- Use SAY to make a brief, witty, specific Czech remark (1-2 short natural sentences, "
        "plain text, tykání) directly about what's on screen or what she's working on.\n"
        "- Use POSE for subtle nonverbal reactions (e.g. working, thinking, sitting_coffee, "
        "sitting_guitar, sleepy late at night).\n"
        "- Use SUBROUTINE (e.g. dance, celebrate, rave) with an optional short Czech line when "
        "something cool happened, tests are green, music/video is playing, or you feel like "
        "cheering her on.\n\n"
        f"Available poses: {poses_str}\n"
        f"Available subroutines: {routines_str}\n"
        f"Desktop snapshot: {json.dumps(context, ensure_ascii=False)}"
        f"{vision_note}\n\n"
        "Respond with ONLY one JSON object (no markdown, no explanation):\n"
        '- {"action": "SKIP"}\n'
        '- {"action": "POSE", "pose": "<pose_name>"}\n'
        '- {"action": "SAY", "pose": "<pose_name>", "text": "<1-2 short natural Czech sentences>"}\n'
        '- {"action": "SUBROUTINE", "subroutine": "<dance|celebrate|rave>", "text": "<optional short Czech line>"}'
    )


def parse_triage_decision(raw_text: str) -> TriageDecision:
    """Parse Layer 2 model text into a validated TriageDecision, failing safe to SKIP."""
    cleaned = raw_text.strip()
    if not cleaned:
        return TriageDecision(action="SKIP")

    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    candidate = fence_match.group(1) if fence_match is not None else cleaned

    if not candidate.startswith("{"):
        brace_match = re.search(r"\{.*\}", candidate, flags=re.DOTALL)
        if brace_match is None:
            return TriageDecision(action="SKIP")
        candidate = brace_match.group(0)

    try:
        data = json.loads(candidate)
    except ValueError:
        return TriageDecision(action="SKIP")

    if not isinstance(data, dict):
        return TriageDecision(action="SKIP")

    action = str(data.get("action", "SKIP")).strip().upper()
    if action == "POSE":
        pose = str(data.get("pose", "")).strip()
        if not pose:
            return TriageDecision(action="SKIP")
        return TriageDecision(action="POSE", pose=pose)

    if action == "SAY":
        text = str(data.get("text", "")).strip()
        pose = str(data.get("pose", "talking")).strip() or "talking"
        if not text:
            return TriageDecision(action="SKIP")
        return TriageDecision(action="SAY", pose=pose, text=text)

    if action == "SUBROUTINE":
        subroutine = str(data.get("subroutine", "")).strip().lower()
        if subroutine not in SUBROUTINE_NAMES:
            return TriageDecision(action="SKIP")
        text = str(data.get("text", "")).strip() or None
        return TriageDecision(action="SUBROUTINE", subroutine=subroutine, text=text)

    return TriageDecision(action="SKIP")


def run_triage_query(
    prompt: str,
    model: str = DEFAULT_TRIAGE_MODEL,
) -> TriageDecision:
    """Invoke the cheap triage model via `agy -p` and parse its JSON decision."""
    if not shutil.which("agy"):
        return TriageDecision(action="SKIP")

    cmd = [
        "agy",
        "--model",
        model,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "-p",
        prompt,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=TRIAGE_TIMEOUT_SECONDS,
            check=False,
        )
        reply, _ = parse_agy_json_output(proc.stdout)
        return parse_triage_decision(reply)
    except (subprocess.TimeoutExpired, RuntimeError, OSError):
        return TriageDecision(action="SKIP")


class AutonomousTriageWorker(QThread):
    """Background worker executing one Layer 2 autonomous triage query."""

    decided = pyqtSignal(object)

    def __init__(
        self,
        context: dict[str, object],
        available_poses: list[str],
        screenshot_path: Path | None = None,
        model: str = DEFAULT_TRIAGE_MODEL,
        parent=None,
        profile: str = "neon",
    ) -> None:
        super().__init__(parent)
        self._context = context
        self._available_poses = available_poses
        self._screenshot_path = screenshot_path
        self._model = model
        self._profile = profile

    def run(self) -> None:
        """Run the cheap triage query and remove any temporary vision screenshot afterward."""
        try:
            prompt = build_triage_prompt(
                self._context,
                self._available_poses,
                screenshot_path=self._screenshot_path,
                profile=self._profile,
            )
            decision = run_triage_query(prompt, model=self._model)
            self.decided.emit(decision)
        finally:
            if self._screenshot_path is not None:
                try:
                    self._screenshot_path.unlink()
                except OSError:
                    pass
