"""Shared JSONL message bus so all desktop pet profiles can see what was said."""

from __future__ import annotations

import json
import time
from pathlib import Path

from neon_pet.paths import get_bus_path
from neon_pet.paths import get_bus_seen_path

MAX_BUS_LINES = 200
TRIMMED_BUS_LINES = 120
MAX_INJECTED_MESSAGES = 6
MAX_BUS_AGE_MS = 15 * 60 * 1000
IGNORED_BUBBLES = frozenset({"...", "Looking at screen..."})


def append_bus_message(
    sender: str,
    text: str,
    *,
    target: str = "all",
    kind: str = "say",
    now_ms: int | None = None,
    bus_path: Path | None = None,
) -> dict[str, object] | None:
    """
    Append one message to the shared pet bus JSONL log and trim old lines.

    Args:
        sender: Profile name (`neon`, `claude`, `astra`) or `"user"`.
        text: Plain-text message content.
        target: Recipient profile name or `"all"`.
        kind: Event kind (`"say"`, `"chat"`, `"post"`).
        now_ms: Optional Unix timestamp in milliseconds.
        bus_path: Optional override for the bus file path.

    Returns:
        Written entry dict, or None when text is empty or ignored.
    """
    cleaned = text.strip()
    if not cleaned or cleaned in IGNORED_BUBBLES:
        return None

    path = bus_path if bus_path is not None else get_bus_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry: dict[str, object] = {
        "at": int(time.time() * 1000) if now_ms is None else int(now_ms),
        "from": sender.strip().lower() or "neon",
        "to": target.strip().lower() or "all",
        "kind": kind.strip().lower() or "say",
        "text": cleaned,
    }
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        _trim_bus_file(path)
    except OSError:
        return None
    return entry


def read_bus_messages(
    *,
    limit: int = 20,
    since_ms: int = 0,
    exclude_sender: str | None = None,
    bus_path: Path | None = None,
) -> list[dict[str, object]]:
    """
    Read recent messages from the shared pet bus log.

    Args:
        limit: Maximum number of trailing entries to return.
        since_ms: Only include entries with `at > since_ms`.
        exclude_sender: Optional sender name to filter out.
        bus_path: Optional override for the bus file path.

    Returns:
        Chronologically ordered list of bus message dicts.
    """
    path = bus_path if bus_path is not None else get_bus_path()
    if not path.is_file():
        return []

    excluded = exclude_sender.strip().lower() if exclude_sender else None
    items: list[dict[str, object]] = []
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []

    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            item = json.loads(stripped)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        at = int(item.get("at", 0) or 0)
        if at <= since_ms:
            continue
        sender = str(item.get("from", "")).strip().lower()
        if excluded and sender == excluded:
            continue
        items.append(item)

    if limit > 0:
        return items[-limit:]
    return items


def consume_unseen_bus_messages(
    profile: str,
    conversation_id: str,
    now_ms: int,
    *,
    max_age_ms: int = MAX_BUS_AGE_MS,
    bus_path: Path | None = None,
    seen_path: Path | None = None,
) -> str | None:
    """
    Read unseen messages from other profiles on the shared bus and advance cursor.

    Args:
        profile: Active agent profile (`neon`, `claude`, `astra`).
        conversation_id: Active conversation identifier.
        now_ms: Current Unix timestamp in milliseconds.
        max_age_ms: Ignore messages older than this window.
        bus_path: Optional override for the bus file path.
        seen_path: Optional override for the per-profile cursor file path.

    Returns:
        Compact multi-line summary for PreInvocation injection, or None when empty.
    """
    cursor_path = seen_path if seen_path is not None else get_bus_seen_path()
    seen = _load_seen_cursors(cursor_path)
    cursor_key = f"{profile.strip().lower()}:{conversation_id}"
    last_seen = int(seen.get(cursor_key, 0))
    cutoff = max(last_seen, now_ms - max_age_ms)

    messages = read_bus_messages(
        limit=MAX_INJECTED_MESSAGES,
        since_ms=cutoff,
        exclude_sender=profile,
        bus_path=bus_path,
    )
    if not messages:
        return None

    max_at = max(int(item.get("at", 0) or 0) for item in messages)
    seen[cursor_key] = max(last_seen, max_at)
    try:
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        cursor_path.write_text(json.dumps(seen), encoding="utf-8")
    except OSError:
        pass

    formatted = [
        f"{item.get('from', '?')}: {item.get('text', '')}"
        for item in messages
        if str(item.get("text", "")).strip()
    ]
    if not formatted:
        return None
    return "[Pet bus] " + " | ".join(formatted)


def _trim_bus_file(path: Path) -> None:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(lines) > MAX_BUS_LINES:
        path.write_text("\n".join(lines[-TRIMMED_BUS_LINES:]) + "\n", encoding="utf-8")


def _load_seen_cursors(path: Path) -> dict[str, int]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
