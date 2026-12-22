"""X11 window discovery and perch-position geometry for Neon Pet."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass

IGNORED_TITLES = frozenset({"Neon Pet", "Claude Pet", "Astra Pet", "Pracovní plocha", "Desktop"})
TITLEBAR_HEIGHT_PX = 32
SPRITE_BOTTOM_MARGIN_PX = 12


def _is_ignored_window_title(title: str) -> bool:
    if title in IGNORED_TITLES:
        return True
    return title.endswith(" Pet") or title.endswith(" Pet Bubble") or title.endswith(" Pet Chat")


@dataclass(frozen=True)
class DesktopWindow:
    """Geometry and metadata of a single X11 top-level window."""

    window_id: int
    desktop: int
    x: int
    y: int
    width: int
    height: int
    title: str


def list_current_workspace_windows() -> tuple[list[DesktopWindow], int | None]:
    """
    Query X11 for windows on the active virtual desktop and the focused window ID.

    Returns:
        Tuple of `(windows_on_current_desktop, active_window_id)`.
    """
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return [], None

    if not (shutil.which("xprop") and shutil.which("wmctrl")):
        return [], None

    root_out = run_x11_cmd(["xprop", "-root", "_NET_ACTIVE_WINDOW", "_NET_CURRENT_DESKTOP"])
    wmctrl_out = run_x11_cmd(["wmctrl", "-lG"])
    if not root_out or not wmctrl_out:
        return [], None

    current_desktop = parse_current_desktop(root_out)
    active_id = parse_active_window_id(root_out)
    all_windows = parse_wmctrl_windows(wmctrl_out)

    visible = [
        win
        for win in all_windows
        if not _is_ignored_window_title(win.title)
        and win.width >= 160
        and win.height >= 120
        and (current_desktop is None or win.desktop in (current_desktop, -1))
    ]
    return visible, active_id


def run_x11_cmd(args: list[str]) -> str:
    """Run a short X11 inspection command and return stdout, or empty string on failure."""
    try:
        result = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=1.0,
        )
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_current_desktop(xprop_output: str) -> int | None:
    """Extract `_NET_CURRENT_DESKTOP` index from `xprop -root` output."""
    match = re.search(r"_NET_CURRENT_DESKTOP\([^)]+\)\s*=\s*(-?\d+)", xprop_output)
    if match is None:
        return None
    return int(match.group(1))


def parse_active_window_id(xprop_output: str) -> int | None:
    """Extract `_NET_ACTIVE_WINDOW` hex ID from `xprop -root` output."""
    match = re.search(r"_NET_ACTIVE_WINDOW\([^)]+\):.*?(0x[0-9a-fA-F]+)", xprop_output)
    if match is None:
        return None
    wid = int(match.group(1), 16)
    return wid if wid != 0 else None


def parse_wmctrl_windows(wmctrl_output: str) -> list[DesktopWindow]:
    """Parse `wmctrl -lG` lines into DesktopWindow records."""
    windows: list[DesktopWindow] = []
    for line in wmctrl_output.splitlines():
        parts = line.split(None, 7)
        if len(parts) < 8:
            continue

        try:
            wid = int(parts[0], 16)
            desktop = int(parts[1])
            x = int(parts[2])
            y = int(parts[3])
            width = int(parts[4])
            height = int(parts[5])
        except ValueError:
            continue

        title = parts[7].strip()
        windows.append(
            DesktopWindow(
                window_id=wid,
                desktop=desktop,
                x=x,
                y=y,
                width=width,
                height=height,
                title=title,
            )
        )
    return windows


def find_target_window(
    windows: list[DesktopWindow],
    active_id: int | None,
    query: str = "active",
) -> DesktopWindow | None:
    """
    Pick a window matching `active` or a case-insensitive title substring.

    Args:
        windows: Candidate windows on the current workspace.
        active_id: Currently focused X11 window ID, if known.
        query: Either `"active"` or a title substring such as `"Firefox"`.

    Returns:
        Matching DesktopWindow or None when nothing matches.
    """
    if not windows:
        return None

    if query.lower() == "active":
        for win in windows:
            if win.window_id == active_id:
                return win
        return None

    needle = query.lower()
    for win in windows:
        if needle in win.title.lower():
            return win
    return None


def compute_perch_position(
    target: DesktopWindow,
    pet_win_w: int,
    pet_win_h: int,
    sprite_h: int,
    screen_w: int,
    screen_h: int,
    titlebar_h: int = TITLEBAR_HEIGHT_PX,
    seat_overlap_px: int = 0,
    sprite_bottom_margin_px: int = SPRITE_BOTTOM_MARGIN_PX,
    side: str = "right",
    slot_index: int = 0,
    slot_spacing_px: int = 150,
) -> tuple[int, int, str]:
    """
    Compute top-left NeonPetWindow coordinates to sit on a window's top edge or bottom corner.

    Args:
        target: X11 window geometry to perch on.
        pet_win_w: Width of NeonPetWindow in pixels.
        pet_win_h: Height of NeonPetWindow in pixels.
        sprite_h: Visible scaled sprite height in pixels.
        screen_w: Primary screen width in pixels.
        screen_h: Primary screen height in pixels.
        titlebar_h: Estimated window-manager titlebar height above client area.
        seat_overlap_px: Downward pixel overlap so dangling legs hang over the titlebar.
        sprite_bottom_margin_px: Distance in pixels from sprite feet to window bottom edge.
        side: Preferred horizontal anchor (`"right"` or `"left"`).
        slot_index: Horizontal slot offset (`0` = rightmost, `1` = next left, `2` = further left).
        slot_spacing_px: Horizontal spacing in pixels between adjacent pet slots.

    Returns:
        Tuple `(win_x, win_y, mode)` where `mode` is `"top"` or `"corner"`.
    """
    top_edge_y = target.y - titlebar_h
    feet_offset_from_top = pet_win_h - sprite_bottom_margin_px
    sprite_top_when_perched = top_edge_y + seat_overlap_px - sprite_h
    slot_offset = max(0, slot_index) * max(1, slot_spacing_px)

    if sprite_top_when_perched >= -16:
        if side == "left":
            anchor_x = target.x + int(target.width * 0.25) - (pet_win_w // 2) + slot_offset
        else:
            anchor_x = target.x + int(target.width * 0.80) - (pet_win_w // 2) - slot_offset
        anchor_x = max(target.x - (pet_win_w // 4), anchor_x)
        win_x = max(0, min(screen_w - pet_win_w, anchor_x))
        win_y = top_edge_y + seat_overlap_px - feet_offset_from_top
        return win_x, win_y, "top"

    if side == "left":
        corner_x = target.x + 8 + slot_offset
    else:
        corner_x = target.x + target.width - pet_win_w - 8 - slot_offset
    corner_y = target.y + target.height - feet_offset_from_top - 8
    win_x = max(0, min(screen_w - pet_win_w, corner_x))
    win_y = max(0, min(screen_h - feet_offset_from_top, corner_y))
    return win_x, win_y, "corner"
