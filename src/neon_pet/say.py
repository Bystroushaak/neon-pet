"""CLI client sending speech bubbles and pose commands to the desktop pet."""

from __future__ import annotations

import sys
import json
import socket
import argparse
from pathlib import Path

from neon_pet.paths import get_socket_path
from neon_pet.paths import get_profile_name
from neon_pet.paths import set_profile_name


def main(argv: list[str] | None = None) -> None:
    """Parse CLI arguments and send a JSON command over the pet Unix socket."""
    parser = argparse.ArgumentParser(description="Speak or change pose on Neon desktop pet.")
    parser.add_argument(
        "--profile",
        default=get_profile_name(),
        help="Pet profile name (`neon`, `claude`, `astra`, ...).",
    )
    parser.add_argument("text", nargs="*", help="Speech bubble text to display.")
    parser.add_argument(
        "--pose",
        default="",
        help="Pose name (idle, talking, working, thinking, headpat, sleepy).",
    )
    parser.add_argument(
        "--duration-ms",
        type=int,
        default=0,
        help="Override display duration in milliseconds.",
    )
    parser.add_argument(
        "--subroutine",
        default="",
        help="Run a choreography subroutine (dance, celebrate, alarm, mail).",
    )
    parser.add_argument(
        "--goto",
        default="",
        help="Walk and perch on a window (`active` or title substring).",
    )
    parser.add_argument("--clear", action="store_true", help="Hide the current speech bubble.")
    parser.add_argument("--quit", action="store_true", help="Stop the desktop pet daemon.")
    args = parser.parse_args(argv)
    set_profile_name(args.profile)

    payload = build_payload(args)
    send_command(payload, get_socket_path())


def build_payload(args: argparse.Namespace) -> dict[str, object]:
    """Build the JSON command dict from parsed CLI flags."""
    if args.quit:
        return {"cmd": "quit"}

    if args.clear:
        return {"cmd": "clear"}

    text = " ".join(args.text).strip()
    if args.goto:
        payload: dict[str, object] = {"cmd": "goto", "target": args.goto}
        if text:
            payload["text"] = text
        return payload

    if args.subroutine:
        payload: dict[str, object] = {"cmd": "subroutine", "name": args.subroutine}
        if text:
            payload["text"] = text
        return payload

    if text:
        payload: dict[str, object] = {
            "cmd": "say",
            "text": text,
            "pose": args.pose or "talking",
        }
        if args.duration_ms > 0:
            payload["duration_ms"] = args.duration_ms
        return payload

    if args.pose:
        return {"cmd": "pose", "pose": args.pose, "duration_ms": args.duration_ms}

    raise ValueError("provide speech text, --pose, --clear, or --quit")


def send_command(payload: dict[str, object], socket_path: Path | None = None) -> None:
    """Deliver a single JSON line to the running desktop pet socket."""
    target = socket_path if socket_path is not None else get_socket_path()
    if not target.exists():
        raise ValueError(f"pet socket not found at {target} (is neon-pet running?)")

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(1.0)
        client.connect(str(target))
        client.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as err:
        print(err, file=sys.stderr)
        sys.exit(1)
