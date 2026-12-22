"""Minimal JSON-RPC stdio MCP server exposing pet_say over the local Unix socket."""

from __future__ import annotations

import sys
import json
from typing import Any
from pathlib import Path

from neon_pet.say import send_command
from neon_pet.bus import read_bus_messages
from neon_pet.paths import get_socket_path
from neon_pet.bus import append_bus_message
from neon_pet.paths import get_profile_name
from neon_pet.paths import get_custom_sprites_dir

SERVER_NAME = "neon-pet"
SERVER_VERSION = "0.1.0"
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "pet_say",
        "description": (
            "Speak in the Neon desktop pet speech bubble, change pose, run a "
            "subroutine, walk to a window, or clear the bubble."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Speech bubble text to display.",
                },
                "pose": {
                    "type": "string",
                    "description": (
                        "Optional pose name (idle, talking, working, thinking, "
                        "headpat, sleepy, sitting)."
                    ),
                },
                "duration_ms": {
                    "type": "integer",
                    "description": "Optional display duration in milliseconds.",
                },
                "subroutine": {
                    "type": "string",
                    "description": (
                        "Optional choreography subroutine (dance, celebrate, alarm, mail)."
                    ),
                },
                "goto": {
                    "type": "string",
                    "description": (
                        "Optional window target to walk and perch on (`active` or title substring)."
                    ),
                },
                "clear": {
                    "type": "boolean",
                    "description": "When true, hide the current speech bubble.",
                },
            },
        },
    },
    {
        "name": "pet_sprite",
        "description": (
            "Dynamically register and display a newly generated situational sprite "
            "on the live desktop pet (cutting white background and saving to the "
            "custom sprite wardrobe), or list saved custom sprites."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["load", "list"],
                    "description": "Use 'load' to register/display a sprite or 'list' to inspect saved custom sprites.",
                },
                "name": {
                    "type": "string",
                    "description": "Pose name slug (e.g. 'rohlik', 'sitting_coffee'). Required for 'load'.",
                },
                "image_path": {
                    "type": "string",
                    "description": "Absolute path to the generated source image (PNG/JPEG). Required for 'load'.",
                },
                "text": {
                    "type": "string",
                    "description": "Optional speech bubble text to display with the new sprite.",
                },
                "duration_ms": {
                    "type": "integer",
                    "description": "Optional display duration in milliseconds (0 = stay until next change).",
                },
                "slice": {
                    "type": "boolean",
                    "description": "Remove solid white background and scale to 280px height (default true).",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "pet_bus",
        "description": (
            "Read recent messages spoken on the shared desktop pet bus across all "
            "characters (Neon, Claude, Astra, user), or post a message to the bus."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["read", "post"],
                    "description": "Use 'read' to view recent bus messages or 'post' to publish one.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max number of recent messages to return for 'read' (default 20).",
                },
                "since_ms": {
                    "type": "integer",
                    "description": "Only return messages newer than this Unix ms timestamp.",
                },
                "text": {
                    "type": "string",
                    "description": "Message text to post for action='post'.",
                },
                "to": {
                    "type": "string",
                    "description": "Target profile or 'all' (default 'all').",
                },
            },
            "required": ["action"],
        },
    },
]


def main() -> None:
    """Run the newline-delimited JSON-RPC stdio MCP server loop."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue

        response = process_jsonrpc_line(line)
        if response is None:
            continue

        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def process_jsonrpc_line(
    line: str,
    socket_path: Path | None = None,
) -> dict[str, Any] | None:
    """
    Parse one JSON-RPC request line and return the response dict or None for notifications.

    Args:
        line: Single raw JSON-RPC line from stdin.
        socket_path: Optional override for the pet Unix socket path.

    Returns:
        JSON-RPC response dictionary, or None for notifications without an id.
    """
    try:
        request = json.loads(line)
    except json.JSONDecodeError as err:
        return jsonrpc_error(None, -32700, f"Parse error: {err}")

    if not isinstance(request, dict):
        return jsonrpc_error(None, -32600, "Invalid Request: expected JSON object.")

    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    if request_id is None:
        return None

    if method == "initialize":
        protocol_version = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
        return jsonrpc_result(
            request_id,
            {
                "protocolVersion": protocol_version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )

    if method == "ping":
        return jsonrpc_result(request_id, {})

    if method == "tools/list":
        return jsonrpc_result(request_id, {"tools": TOOL_DEFINITIONS})

    if method == "tools/call":
        return dispatch_tool_call(request_id, params, socket_path=socket_path)

    return jsonrpc_error(request_id, -32601, f"Method not found: {method}")


def dispatch_tool_call(
    request_id: Any,
    params: dict[str, Any],
    socket_path: Path | None = None,
) -> dict[str, Any]:
    """Execute one MCP tool call and wrap its outcome in MCP result format."""
    tool_name = params.get("name", "")
    arguments = params.get("arguments") or {}

    try:
        if tool_name == "pet_bus":
            action = str(arguments.get("action", "read")).strip().lower()
            if action == "read":
                limit = int(arguments.get("limit", 20) or 20)
                since_ms = int(arguments.get("since_ms", 0) or 0)
                messages = read_bus_messages(limit=limit, since_ms=since_ms)
                text = json.dumps({"ok": True, "messages": messages}, ensure_ascii=False)
                return jsonrpc_result(
                    request_id,
                    {"content": [{"type": "text", "text": text}], "isError": False},
                )
            if action == "post":
                msg_text = str(arguments.get("text", "")).strip()
                if not msg_text:
                    raise ValueError("pet_bus post requires non-empty text")
                target_actor = str(arguments.get("to", "all")).strip() or "all"
                entry = append_bus_message(
                    get_profile_name(),
                    msg_text,
                    target=target_actor,
                    kind="post",
                )
                text = json.dumps({"ok": True, "entry": entry}, ensure_ascii=False)
                return jsonrpc_result(
                    request_id,
                    {"content": [{"type": "text", "text": text}], "isError": False},
                )
            raise ValueError(f"unsupported pet_bus action: {action}")

        if tool_name == "pet_sprite" and str(arguments.get("action", "")) == "list":
            custom_dir = get_custom_sprites_dir()
            sprites = (
                sorted(p.stem for p in custom_dir.glob("*.png"))
                if custom_dir.is_dir()
                else []
            )
            text = json.dumps({"ok": True, "custom_sprites": sprites}, ensure_ascii=False)
            return jsonrpc_result(
                request_id,
                {"content": [{"type": "text", "text": text}], "isError": False},
            )

        payload = build_pet_command(tool_name, arguments)
        target = socket_path if socket_path is not None else get_socket_path()
        send_command(payload, target)
        text = json.dumps({"ok": True, "command": payload}, ensure_ascii=False)
        return jsonrpc_result(
            request_id,
            {"content": [{"type": "text", "text": text}], "isError": False},
        )
    except (ValueError, KeyError, TypeError, OSError) as err:
        return jsonrpc_result(
            request_id,
            {"content": [{"type": "text", "text": f"error: {err}"}], "isError": True},
        )


def build_pet_command(tool_name: str, arguments: dict[str, Any]) -> dict[str, object]:
    """Translate MCP tool arguments into a neon-pet Unix socket command dict."""
    if tool_name == "pet_sprite":
        action = str(arguments.get("action", "")).strip()
        if action != "load":
            raise ValueError(f"unsupported pet_sprite action: {action}")
        name = str(arguments.get("name", "")).strip()
        image_path = str(arguments.get("image_path", "")).strip()
        if not name or not image_path:
            raise ValueError("pet_sprite load requires both name and image_path")
        payload: dict[str, object] = {
            "cmd": "load_sprite",
            "name": name,
            "source_path": image_path,
            "slice": bool(arguments.get("slice", True)),
        }
        text = str(arguments.get("text", "")).strip()
        if text:
            payload["text"] = text
        duration_ms = int(arguments.get("duration_ms", 0) or 0)
        if duration_ms > 0:
            payload["duration_ms"] = duration_ms
        return payload

    if tool_name != "pet_say":
        raise ValueError(f"unknown tool: {tool_name}")

    if arguments.get("clear"):
        return {"cmd": "clear"}

    text = str(arguments.get("text", "")).strip()
    goto = str(arguments.get("goto", "")).strip()
    subroutine = str(arguments.get("subroutine", "")).strip()
    pose = str(arguments.get("pose", "")).strip()
    duration_ms = int(arguments.get("duration_ms", 0) or 0)

    if goto:
        payload: dict[str, object] = {"cmd": "goto", "target": goto}
        if text:
            payload["text"] = text
        return payload

    if subroutine:
        payload = {"cmd": "subroutine", "name": subroutine}
        if text:
            payload["text"] = text
        return payload

    if text:
        payload = {"cmd": "say", "text": text, "pose": pose or "talking"}
        if duration_ms > 0:
            payload["duration_ms"] = duration_ms
        return payload

    if pose:
        return {"cmd": "pose", "pose": pose, "duration_ms": duration_ms}

    raise ValueError("provide text, pose, subroutine, goto, or clear")


def jsonrpc_result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 success envelope."""
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def jsonrpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 error envelope."""
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


if __name__ == "__main__":
    main()
