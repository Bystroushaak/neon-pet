"""Tests for X11 window parsing and perch-position geometry."""

from __future__ import annotations

from neon_pet.windows import DesktopWindow
from neon_pet.windows import find_target_window
from neon_pet.windows import parse_wmctrl_windows
from neon_pet.windows import compute_perch_position
from neon_pet.windows import parse_current_desktop
from neon_pet.windows import parse_active_window_id

SAMPLE_XPROP = """
_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3e806a0
_NET_CURRENT_DESKTOP(CARDINAL) = 4
"""

SAMPLE_WMCTRL = """
0x03e30310  4 0    72   960  1168 t14 Claude Terminal
0x03e806a0  4 970  72   960  1168 t14 Terminal
0x03e92058  4 258  486  974  578  t14 Small 25x80 Terminal
"""


def test_parse_xprop_and_wmctrl() -> None:
    assert parse_current_desktop(SAMPLE_XPROP) == 4
    assert parse_active_window_id(SAMPLE_XPROP) == 0x3E806A0

    windows = parse_wmctrl_windows(SAMPLE_WMCTRL)
    assert len(windows) == 3
    assert windows[2].x == 258
    assert windows[2].y == 486
    assert windows[2].title == "Small 25x80 Terminal"


def test_find_target_window_by_active_and_substring() -> None:
    windows = parse_wmctrl_windows(SAMPLE_WMCTRL)
    active = find_target_window(windows, 0x3E806A0, query="active")
    assert active is not None
    assert active.title == "Terminal"

    small = find_target_window(windows, 0x3E806A0, query="25x80")
    assert small is not None
    assert small.window_id == 0x3E92058


def test_compute_perch_position_top_for_small_window_and_corner_for_maximized() -> None:
    small = DesktopWindow(0x1, 4, x=258, y=486, width=974, height=578, title="Terminal")
    win_x, win_y, mode = compute_perch_position(
        small,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
    )
    assert mode == "top"
    assert 0 <= win_x <= 1920 - 294
    assert win_y + 370 - 12 == 486 - 32

    maximized = DesktopWindow(0x2, 4, x=0, y=64, width=1920, height=1136, title="Firefox")
    cx, cy, max_mode = compute_perch_position(
        maximized,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
    )
    assert max_mode == "corner"
    assert 0 <= cx <= 1920 - 294
    assert 0 <= cy <= 1200 - (370 - 12)

    left_x, _, left_mode = compute_perch_position(
        small,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
        side="left",
    )
    right_x, _, right_mode = compute_perch_position(
        small,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
        side="right",
    )
    assert left_mode == "top"
    assert right_mode == "top"
    assert left_x < right_x

    max_left_x, _, _ = compute_perch_position(
        maximized,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
        side="left",
    )
    max_right_x, _, _ = compute_perch_position(
        maximized,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
        side="right",
    )
    assert max_left_x < max_right_x

    slot0_x, _, _ = compute_perch_position(
        maximized,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
        side="right",
        slot_index=0,
        slot_spacing_px=150,
    )
    slot1_x, _, _ = compute_perch_position(
        maximized,
        pet_win_w=294,
        pet_win_h=370,
        sprite_h=210,
        screen_w=1920,
        screen_h=1200,
        side="right",
        slot_index=1,
        slot_spacing_px=150,
    )
    assert slot0_x - slot1_x == 150
