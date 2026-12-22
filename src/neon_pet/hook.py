"""Antigravity lifecycle hook bridge for the Neon desktop pet."""

from __future__ import annotations

import sys
import json
import time
import socket
from pathlib import Path
from collections import Counter

from neon_pet.paths import get_seen_path
from neon_pet.paths import get_socket_path
from neon_pet.paths import get_profile_name
from neon_pet.paths import get_interactions_path
from neon_pet.bus import consume_unseen_bus_messages
from neon_pet.paths import get_active_conversation_path

MAX_EVENT_AGE_MS = 15 * 60 * 1000
MAX_LOG_LINES = 200
TRIMMED_LOG_LINES = 100

INTERACTION_LABELS = {
    "headpat": "headpat",
    "poke": "poke while working",
    "sleepy_tap": "sleepy tap",
}


def main() -> None:
    """Process one Antigravity hook payload from stdin."""
    raw = sys.stdin.read().strip()
    if not raw:
        return

    payload = json.loads(raw)
    response = handle_hook_event(payload, int(time.time() * 1000))
    if response is not None:
        print(json.dumps(response, ensure_ascii=False))


def handle_hook_event(payload: dict[str, object], now_ms: int) -> dict[str, object] | None:
    """
    Dispatch a single hook event to the pet socket and build optional PreInvocation injection.

    Args:
        payload: Parsed JSON hook payload from Antigravity.
        now_ms: Current Unix timestamp in milliseconds.

    Returns:
        JSON-serializable dict for stdout, or None when silent.
    """
    event_name = str(payload.get("hookEventName", ""))
    conversation_id = str(
        payload.get("conversationId") or payload.get("conversation_id") or "default"
    )

    if event_name == "PreToolUse":
        if is_pet_tool_call(payload):
            return None

        send_pet_pose("working", duration_ms=20000)
        return None

    if event_name == "Stop":
        send_pet_pose("idle", duration_ms=0)
        return None

    if event_name == "PreInvocation":
        if conversation_id and conversation_id != "default":
            record_active_conversation(conversation_id, now_ms)
        send_pet_pose("thinking", duration_ms=15000)
        notes = [
            part
            for part in (
                consume_interactions(conversation_id, now_ms),
                consume_unseen_bus_messages(get_profile_name(), conversation_id, now_ms),
            )
            if part is not None
        ]
        if notes:
            return {
                "injectSteps": [
                    {"systemMessage": {"systemMessage": "\n".join(notes)}},
                ]
            }

    return None


def record_active_conversation(conversation_id: str, now_ms: int) -> None:
    """Persist the most recently active Antigravity conversation ID for mini-chat routing."""
    path = get_active_conversation_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"conversation_id": conversation_id, "at": now_ms}),
        encoding="utf-8",
    )


def is_pet_tool_call(payload: dict[str, object]) -> bool:
    """Return True when a PreToolUse hook payload targets the neon-pet MCP tool."""
    tool_name = str(payload.get("toolName") or payload.get("tool_name") or "")
    if tool_name in (
        "pet_say",
        "pet_sprite",
        "mcp__neon-pet__pet_say",
        "mcp__neon-pet__pet_sprite",
    ):
        return True

    tool_input = payload.get("toolInput") or payload.get("tool_input")
    if isinstance(tool_input, dict):
        if str(tool_input.get("ServerName", "")) == "neon-pet":
            return True
        if str(tool_input.get("ToolName", "")) in ("pet_say", "pet_sprite"):
            return True

    return False


def send_pet_pose(pose: str, duration_ms: int, socket_path: Path | None = None) -> bool:
    """Best-effort pose update over the local Unix socket."""
    target = socket_path if socket_path is not None else get_socket_path()
    if not target.exists():
        return False

    payload = (
        json.dumps({"cmd": "pose", "pose": pose, "duration_ms": duration_ms, "source": "hook"})
        + "\n"
    )
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(0.25)
            client.connect(str(target))
            client.sendall(payload.encode("utf-8"))
        return True
    except OSError:
        return False


def consume_interactions(conversation_id: str, now_ms: int) -> str | None:
    """
    Read unseen user interactions for this conversation and advance the cursor.

    Args:
        conversation_id: Active Antigravity conversation identifier.
        now_ms: Current Unix timestamp in milliseconds.

    Returns:
        Compact summary line to inject into PreInvocation, or None when empty.
    """
    interactions_path = get_interactions_path()
    if not interactions_path.is_file():
        return None

    lines = [
        line
        for line in interactions_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not lines:
        return None

    seen = load_seen_cursors()
    last_seen = int(seen.get(conversation_id, 0))
    cutoff = max(last_seen, now_ms - MAX_EVENT_AGE_MS)

    counts: Counter[str] = Counter()
    max_at = last_seen
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue

        at = int(item.get("at", 0))
        if at <= cutoff:
            continue

        kind = str(item.get("type", ""))
        if kind:
            counts[kind] += 1
        if at > max_at:
            max_at = at

    if not counts:
        return None

    seen[conversation_id] = max_at
    seen_path = get_seen_path()
    seen_path.parent.mkdir(parents=True, exist_ok=True)
    seen_path.write_text(json.dumps(seen), encoding="utf-8")

    if len(lines) > MAX_LOG_LINES:
        interactions_path.write_text(
            "\n".join(lines[-TRIMMED_LOG_LINES:]) + "\n",
            encoding="utf-8",
        )

    parts = []
    for kind, count in counts.items():
        label = INTERACTION_LABELS.get(kind, kind)
        parts.append(f"{label} ({count}x)" if count > 1 else label)
    return f"[Neon pet] Interactions since last turn: {', '.join(parts)}."


def load_seen_cursors() -> dict[str, int]:
    """Load per-conversation interaction timestamps from disk."""
    seen_path = get_seen_path()
    if not seen_path.is_file():
        return {}

    try:
        data = json.loads(seen_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    try:
        main()
    except ValueError:
        pass
