"""Filesystem paths for runtime state, Unix socket, and bundled sprites."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

ENV_DATA_DIR = "NEON_PET_DATA_DIR"
REPO_SPRITES_DIR = Path(__file__).resolve().parents[2] / "assets" / "sprites" / "neon"


def get_data_dir() -> Path:
    """Return the runtime data directory, honoring NEON_PET_DATA_DIR when set."""
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override).expanduser()

    return Path.home() / ".local" / "share" / "neon-pet"


def get_socket_path() -> Path:
    """Return the Unix domain socket path for IPC commands."""
    return get_data_dir() / "pet.sock"


def get_pid_path() -> Path:
    """Return the PID file path for the running daemon."""
    return get_data_dir() / "pet.pid"


def get_position_path() -> Path:
    """Return the saved window coordinates file path."""
    return get_data_dir() / "position.json"


def get_interactions_path() -> Path:
    """Return the JSONL log path for user clicks and pokes."""
    return get_data_dir() / "interactions.jsonl"


def get_seen_path() -> Path:
    """Return the per-conversation interaction cursor file path."""
    return get_data_dir() / "seen.json"


def get_chat_session_path() -> Path:
    """Return the persisted mini-chat conversation ID file path."""
    return get_data_dir() / "chat_session.json"


def get_active_conversation_path() -> Path:
    """Return the file recording the most recent active Antigravity conversation ID."""
    return get_data_dir() / "active_conversation.json"


def get_inbox_socket_path() -> Path:
    """Return the Unix domain socket path for live session mini-chat delivery."""
    return get_data_dir() / "chat_inbox.sock"


def get_screenshots_dir() -> Path:
    """Return the ephemeral /tmp directory where mini-chat screenshots are saved."""
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override).expanduser() / "screenshots"

    return Path(tempfile.gettempdir()) / "neon-pet-screenshots"


def get_custom_sprites_dir() -> Path:
    """Return the user-local directory for dynamically generated custom sprites."""
    return get_data_dir() / "sprites" / "custom"


def get_default_sprites_dir() -> Path:
    """Return the bundled sprite directory, falling back to the user data dir."""
    if REPO_SPRITES_DIR.is_dir():
        return REPO_SPRITES_DIR

    return get_data_dir() / "sprites" / "neon"
