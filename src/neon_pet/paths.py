"""Filesystem paths for runtime state, Unix socket, and bundled sprites."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

ENV_DATA_DIR = "NEON_PET_DATA_DIR"
ENV_PROFILE = "NEON_PET_PROFILE"
DEFAULT_PROFILE = "neon"
REPO_SPRITES_ROOT = Path(__file__).resolve().parents[2] / "assets" / "sprites"
REPO_SPRITES_DIR = REPO_SPRITES_ROOT / DEFAULT_PROFILE


def get_profile_name() -> str:
    """Return active pet profile name (`neon`, `claude`, `astra`, ...)."""
    raw = os.environ.get(ENV_PROFILE, "").strip().lower()
    return raw or DEFAULT_PROFILE


def set_profile_name(profile: str) -> str:
    """Set the active pet profile in process environment and return normalized name."""
    cleaned = profile.strip().lower() or DEFAULT_PROFILE
    os.environ[ENV_PROFILE] = cleaned
    return cleaned


def get_shared_data_dir() -> Path:
    """Return the shared root data directory across all pet profiles."""
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override).expanduser()

    return Path.home() / ".local" / "share" / "neon-pet"


def get_bus_path() -> Path:
    """Return the shared JSONL message bus path visible to all pet profiles."""
    return get_shared_data_dir() / "bus.jsonl"


def get_bus_seen_path() -> Path:
    """Return the per-profile bus read cursor file path."""
    return get_data_dir() / "bus_seen.json"


def get_data_dir() -> Path:
    """Return the runtime data directory, honoring NEON_PET_DATA_DIR and profile."""
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override).expanduser()

    base = get_shared_data_dir()
    profile = get_profile_name()
    if profile == DEFAULT_PROFILE:
        return base

    return base / "profiles" / profile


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


def get_default_sprites_dir(profile: str | None = None) -> Path:
    """Return the bundled sprite directory for the active profile, falling back to data dir."""
    active_profile = (profile or get_profile_name()).strip().lower() or DEFAULT_PROFILE
    repo_candidate = REPO_SPRITES_ROOT / active_profile
    if repo_candidate.is_dir():
        return repo_candidate

    local_candidate = get_data_dir() / "sprites" / active_profile
    if local_candidate.is_dir():
        return local_candidate

    if REPO_SPRITES_DIR.is_dir():
        return REPO_SPRITES_DIR

    return get_data_dir() / "sprites" / DEFAULT_PROFILE
