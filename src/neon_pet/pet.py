"""PyQt6 frameless transparent X11 desktop pet window and Unix socket server."""

from __future__ import annotations

import os
import sys
import json
import math
import time
import random
import shutil
import signal
import socket
import argparse
import subprocess
from pathlib import Path
from datetime import datetime
from collections.abc import Callable

from PyQt6.QtGui import QPen
from PyQt6.QtGui import QFont
from PyQt6.QtGui import QBrush
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QAction
from PyQt6.QtGui import QPixmap
from PyQt6.QtGui import QRegion
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPolygonF
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QRect
from PyQt6.QtCore import QRectF
from PyQt6.QtCore import QPoint
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import QPointF
from PyQt6.QtCore import QSocketNotifier
from PyQt6.QtWidgets import QMenu
from PyQt6.QtWidgets import QWidget
from PyQt6.QtWidgets import QApplication

from neon_pet.bus import append_bus_message
from neon_pet.chat import PetChatPopup
from neon_pet.paths import get_data_dir
from neon_pet.paths import get_pid_path
from neon_pet.chat import AgyChatWorker
from neon_pet.paths import get_socket_path
from neon_pet.paths import get_profile_name
from neon_pet.paths import set_profile_name
from neon_pet.paths import get_position_path
from neon_pet.subroutines import SubroutineStep
from neon_pet.subroutines import SUBROUTINE_NAMES
from neon_pet.subroutines import build_subroutine
from neon_pet.subroutines import parse_custom_steps
from neon_pet.paths import get_interactions_path
from neon_pet.slicer import slice_single_sprite
from neon_pet.music import MusicBeatWorker
from neon_pet.music import bpm_to_rave_step_ms
from neon_pet.windows import find_target_window
from neon_pet.autonomous import AUTONOMOUS_MODES
from neon_pet.autonomous import POLL_INTERVAL_MS
from neon_pet.autonomous import astra_reaction
from neon_pet.autonomous import AutonomousState
from neon_pet.autonomous import TriageDecision
from neon_pet.autonomous import is_window_fullscreen
from neon_pet.autonomous import AutonomousTriageWorker
from neon_pet.windows import compute_perch_position
from neon_pet.chat import capture_screen_screenshot
from neon_pet.chat import clear_chat_conversation_id
from neon_pet.paths import get_custom_sprites_dir
from neon_pet.paths import get_default_sprites_dir
from neon_pet.windows import list_current_workspace_windows

VALID_POSES = (
    "idle",
    "talking",
    "working",
    "thinking",
    "headpat",
    "sleepy",
    "sitting",
    "sitting_2",
    "sitting_talking",
    "sitting_working",
    "sitting_thinking",
    "sitting_headpat",
    "sitting_sleepy",
    "dance_left",
    "dance_right",
    "dance_jump",
    "dance_cheer",
    "rave_1",
    "rave_2",
    "rave_3",
    "rave_4",
    "rave_5",
    "rave_6",
    "rave_7",
    "rave_8",
    "rave_9",
    "rave_10",
    "rave_11",
    "rave_12",
    "rave_13",
    "rave_14",
    "rave_15",
    "rave_16",
    "rave_17",
    "rave_18",
    "rave_19",
    "rave_20",
    "rave_21",
    "rave_22",
    "rave_23",
    "rave_24",
    "hanging",
)
BUBBLE_MAX_WIDTH = 270
BUBBLE_PADDING_X = 14
BUBBLE_PADDING_Y = 10
BUBBLE_GAP = 6
CANVAS_PADDING_TOP = 10
CANVAS_PADDING_BOTTOM = 4
CANVAS_PADDING_SIDE = 4
DRAG_THRESHOLD_PX = 6
SLEEP_IDLE_MS = 10 * 60 * 1000
WALK_STEP_PX = 32
WALK_TICK_MS = 30
FOLLOW_POLL_MS = 2000
WINDOW_MOVE_THRESHOLD_PX = 4
ROAM_INTERVAL_MS = 20000
ROAM_MODES = ("off", "follow", "roam")


def main() -> None:
    """Parse arguments, initialize Qt application, and run the desktop pet."""
    parser = argparse.ArgumentParser(description="Run the Neon desktop pet.")
    parser.add_argument(
        "--profile",
        default=get_profile_name(),
        help="Pet profile name (`neon`, `claude`, `astra`, ...).",
    )
    parser.add_argument(
        "--sprites",
        type=Path,
        default=None,
        help="Directory containing pose PNG files.",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=None,
        help="Initial sprite scale multiplier.",
    )
    args = parser.parse_args()

    profile = set_profile_name(args.profile)
    sprites_dir = args.sprites if args.sprites is not None else get_default_sprites_dir(profile)
    default_scale = 0.75 if profile == "neon" else 0.66
    scale = args.scale if args.scale is not None else default_scale

    get_data_dir().mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)

    pet = NeonPetWindow(sprites_dir=sprites_dir, scale=scale, profile=profile)
    server = CommandSocketServer(get_socket_path(), pet.handle_command)
    pet.destroyed.connect(server.close)

    pid_path = get_pid_path()
    pid_path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())

    signal_pump = QTimer()
    signal_pump.timeout.connect(lambda: None)
    signal_pump.start(250)

    pet.show()
    try:
        exit_code = app.exec()
    finally:
        server.close()
        remove_if_exists(pid_path)
    sys.exit(exit_code)


def load_sprites(
    sprites_dir: Path,
    custom_dir: Path | None = None,
) -> dict[str, QPixmap]:
    """
    Load all bundled pose PNGs plus any saved custom sprites from disk.

    Args:
        sprites_dir: Folder containing bundled `<pose>.png` files.
        custom_dir: Optional folder containing dynamically registered custom PNGs.

    Returns:
        Mapping from pose name to loaded QPixmap.

    Raises:
        ValueError: When `idle.png` is missing or unreadable.
    """
    sprites: dict[str, QPixmap] = {}
    for pose in VALID_POSES:
        path = sprites_dir / f"{pose}.png"
        if not path.is_file():
            continue

        pixmap = QPixmap(str(path))
        if not pixmap.isNull():
            sprites[pose] = pixmap

    if "idle" not in sprites:
        raise ValueError(f"missing required sprite: {sprites_dir / 'idle.png'}")

    extra_dir = custom_dir if custom_dir is not None else get_custom_sprites_dir()
    if extra_dir.is_dir():
        for path in sorted(extra_dir.glob("*.png")):
            name = path.stem.strip()
            if not name or name in sprites:
                continue
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                sprites[name] = pixmap

    return sprites


def record_interaction(kind: str, detail: str | None = None) -> None:
    """Append a single user interaction event to the local JSONL log."""
    path = get_interactions_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": int(time.time() * 1000), "type": kind, "detail": detail}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def remove_if_exists(path: Path) -> None:
    """Unlink a file when present, ignoring missing-file races."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def apply_sticky_all_workspaces(window_id: int, enabled: bool) -> None:
    """Pin or unpin an X11 window across all virtual desktops via EWMH."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return

    wid_hex = hex(window_id)
    if shutil.which("wmctrl"):
        op = "add,sticky" if enabled else "remove,sticky"
        subprocess.run(
            ["wmctrl", "-i", "-r", wid_hex, "-b", op],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    if enabled and shutil.which("xprop"):
        subprocess.run(
            [
                "xprop",
                "-id",
                wid_hex,
                "-f",
                "_NET_WM_DESKTOP",
                "32c",
                "-set",
                "_NET_WM_DESKTOP",
                "0xffffffff",
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def strip_take_focus_protocol(window_id: int) -> None:
    """
    Remove `WM_TAKE_FOCUS` from X11 `WM_PROTOCOLS` so the WM treats the window as ICCCM No Input.

    Qt6 XCB attaches `WM_TAKE_FOCUS` even with `WindowDoesNotAcceptFocus`, which causes
    Muffin/Mutter to treat sticky utility windows as focusable on workspace switches.
    """
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return

    if not shutil.which("xprop"):
        return

    wid_hex = hex(window_id)
    probe = subprocess.run(
        ["xprop", "-id", wid_hex, "WM_PROTOCOLS"],
        check=False,
        capture_output=True,
        text=True,
    )
    if probe.returncode != 0 or "WM_TAKE_FOCUS" not in probe.stdout:
        return

    _, _, rhs = probe.stdout.partition("protocols")
    protocols = [
        atom.strip()
        for atom in rhs.split(",")
        if atom.strip() and atom.strip() != "WM_TAKE_FOCUS"
    ]
    if not protocols:
        return

    subprocess.run(
        [
            "xprop",
            "-id",
            wid_hex,
            "-f",
            "WM_PROTOCOLS",
            "32a",
            "-set",
            "WM_PROTOCOLS",
            ",".join(protocols),
        ],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def make_bubble_font() -> QFont:
    """Return the speech bubble font with Noto Color Emoji fallback."""
    font = QFont()
    font.setFamilies(["Noto Sans", "Sans Serif", "Noto Color Emoji"])
    font.setPointSize(10)
    return font


class SpeechBubbleWindow(QWidget):
    """Separate frameless speech bubble window positioned above or below the pet."""

    def __init__(self, on_dismiss: Callable[[], None]) -> None:
        super().__init__()
        self._on_dismiss = on_dismiss
        self._text = ""
        self._placement = "above"
        self._tail_x = 40.0
        self._box_rect = QRectF()
        self._all_workspaces = True

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("Neon Pet Bubble")

    @property
    def placement(self) -> str:
        """Current vertical placement relative to the pet (`above` or `below`)."""
        return self._placement

    def set_all_workspaces(self, enabled: bool) -> None:
        """Keep sticky workspace flag synchronized with the main pet window."""
        self._all_workspaces = enabled
        if self.isVisible():
            apply_sticky_all_workspaces(int(self.winId()), enabled)

    def show_for(self, text: str, pet_rect: QRect) -> None:
        """Resize and position the bubble above or below `pet_rect` within screen bounds."""
        self._text = text
        metrics = QFontMetrics(make_bubble_font())
        max_text_w = BUBBLE_MAX_WIDTH - BUBBLE_PADDING_X * 2
        text_flags = int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap)
        bound = metrics.boundingRect(0, 0, max_text_w, 300, text_flags, text)

        box_w = min(BUBBLE_MAX_WIDTH, bound.width() + BUBBLE_PADDING_X * 2 + 4)
        box_h = bound.height() + BUBBLE_PADDING_Y * 2
        tail_h = 10
        win_w = box_w + 4
        win_h = box_h + tail_h + 4

        screen = QApplication.primaryScreen()
        bounds = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1200)

        above_y = pet_rect.top() - win_h - BUBBLE_GAP
        if above_y >= bounds.top() + 4:
            self._placement = "above"
            win_y = above_y
            self._box_rect = QRectF(2.0, 2.0, float(box_w), float(box_h))
        else:
            self._placement = "below"
            below_y = pet_rect.bottom() + BUBBLE_GAP
            win_y = min(bounds.bottom() - win_h - 4, below_y)
            self._box_rect = QRectF(2.0, float(tail_h + 2), float(box_w), float(box_h))

        raw_x = pet_rect.center().x() - win_w // 2
        win_x = max(bounds.left() + 6, min(bounds.right() - win_w - 6, raw_x))
        self._tail_x = max(16.0, min(float(win_w - 16), float(pet_rect.center().x() - win_x)))

        self.setFixedSize(win_w, win_h)
        self.move(win_x, win_y)
        if not self.isVisible():
            self.show()
        self.update()

    def showEvent(self, event) -> None:
        """Pin the bubble across all workspaces and drop WM_TAKE_FOCUS once mapped."""
        super().showEvent(event)
        QTimer.singleShot(50, self._sync_x11_hints)

    def _sync_x11_hints(self) -> None:
        wid = int(self.winId())
        apply_sticky_all_workspaces(wid, self._all_workspaces)
        strip_take_focus_protocol(wid)

    def mousePressEvent(self, event) -> None:
        """Dismiss the bubble on left click."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_dismiss()

    def paintEvent(self, _event) -> None:
        """Render the rounded dark speech bubble and directional tail."""
        if not self._text:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setFont(make_bubble_font())

        rect = self._box_rect
        painter.setBrush(QBrush(QColor(20, 20, 32, 238)))
        painter.setPen(QPen(QColor(94, 234, 212, 220), 1.6))
        painter.drawRoundedRect(rect, 11.0, 11.0)

        if self._placement == "below":
            tail = QPolygonF(
                [
                    QPointF(self._tail_x - 6, rect.top() + 1),
                    QPointF(self._tail_x + 6, rect.top() + 1),
                    QPointF(self._tail_x, rect.top() - 8),
                ]
            )
        else:
            tail = QPolygonF(
                [
                    QPointF(self._tail_x - 6, rect.bottom() - 1),
                    QPointF(self._tail_x + 6, rect.bottom() - 1),
                    QPointF(self._tail_x, rect.bottom() + 8),
                ]
            )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(tail)

        text_flags = int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap)
        text_rect = rect.adjusted(
            BUBBLE_PADDING_X,
            BUBBLE_PADDING_Y,
            -BUBBLE_PADDING_X,
            -BUBBLE_PADDING_Y,
        )
        painter.setPen(QPen(QColor(240, 245, 255)))
        painter.drawText(text_rect, text_flags, self._text)


class NeonPetWindow(QWidget):
    """Frameless transparent always-on-top window rendering the sprite and speech bubble."""

    def __init__(self, sprites_dir: Path, scale: float = 0.75, profile: str = "neon") -> None:
        super().__init__()
        self._profile = profile.strip().lower() or "neon"
        self._display_name = self._profile.capitalize()
        self._perch_side = "right"
        self._perch_slot = {"neon": 0, "claude": 1, "astra": 2}.get(self._profile, 0)
        self._sprites = load_sprites(sprites_dir)
        self._scale = scale
        self._pose = "idle"
        self._bubble_text = ""
        self._bubble_rect = QRectF()
        self._always_on_top = True
        self._all_workspaces = True
        self._roam_mode = "follow"
        self._last_followed_window_id: int | None = None
        self._last_followed_geom: tuple[int, int, int, int] | None = None
        self._perched_on_top = False
        self._walk_arrival_perched = False
        self._bob_step = 0
        self._bob_tick_count = 0
        self._hop_px = 0
        self._last_activity_ms = int(time.time() * 1000)
        self._mask_cache: dict[tuple[str, float], QRegion] = {}
        self._last_mask_key: tuple[object, ...] | None = None

        self._press_global: QPoint | None = None
        self._press_window_pos: QPoint | None = None
        self._dragging = False
        self._subroutine_steps: list[SubroutineStep] = []
        self._subroutine_index = 0
        self._subroutine_home: QPoint | None = None
        self._subroutine_loop = False
        self._subroutine_cycle = 0
        self._walk_target: QPoint | None = None
        self._walk_tick_count = 0
        self._walk_arrival_text = ""

        self._bubble_window = SpeechBubbleWindow(on_dismiss=self._clear_bubble)
        self._bubble_window.setWindowTitle(f"{self._display_name} Pet Bubble")
        self._chat_popup = PetChatPopup(display_name=self._display_name)
        self._chat_popup.submitted.connect(self._on_chat_submitted)
        self._chat_worker: AgyChatWorker | None = None
        default_auto_mode = "quiet" if self._profile in ("neon", "astra") else "off"
        self._autonomous_state = AutonomousState(mode=default_auto_mode)
        self._autonomous_worker: AutonomousTriageWorker | None = None
        self._dance_to_music = True
        self._music_dancing = False
        self._music_worker: MusicBeatWorker | None = None

        self._pose_timer = QTimer(self)
        self._pose_timer.setSingleShot(True)
        self._pose_timer.timeout.connect(self._reset_pose_to_idle)

        self._bubble_timer = QTimer(self)
        self._bubble_timer.setSingleShot(True)
        self._bubble_timer.timeout.connect(self._clear_bubble)

        self._subroutine_timer = QTimer(self)
        self._subroutine_timer.setSingleShot(True)
        self._subroutine_timer.timeout.connect(self._advance_subroutine)

        self._walk_timer = QTimer(self)
        self._walk_timer.timeout.connect(self._tick_walk)

        self._roam_timer = QTimer(self)
        self._roam_timer.timeout.connect(self._tick_window_roam)
        self._roam_timer.start(FOLLOW_POLL_MS)

        self._bob_timer = QTimer(self)
        self._bob_timer.timeout.connect(self._tick_bob)
        self._bob_timer.start(1800)

        self._hop_timer = QTimer(self)
        self._hop_timer.setSingleShot(True)
        self._hop_timer.timeout.connect(self._end_hop)

        self._autonomous_timer = QTimer(self)
        self._autonomous_timer.timeout.connect(self._tick_autonomous)
        if self._autonomous_state.mode != "off":
            self._autonomous_timer.start(POLL_INTERVAL_MS)

        self._double_click_timer = QTimer(self)
        self._double_click_timer.setSingleShot(True)
        self._double_click_timer.timeout.connect(self.open_chat_popup)

        self._configure_window()
        self._resize_to_sprite()
        self._restore_position()
        self._update_window_mask()
        self._start_music_worker()

    @property
    def pose(self) -> str:
        """Current active sprite pose."""
        return self._pose

    @property
    def bubble_text(self) -> str:
        """Current speech bubble text, or empty string when hidden."""
        return self._bubble_text

    def _configure_window(self) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if not self._always_on_top:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint

        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle(f"{self._display_name} Pet")

    def _max_sprite_size(self) -> tuple[int, int]:
        max_w = max(pix.width() for pix in self._sprites.values())
        max_h = max(pix.height() for pix in self._sprites.values())
        return int(round(max_w * self._scale)), int(round(max_h * self._scale))

    def _resize_to_sprite(self) -> None:
        sprite_w, sprite_h = self._max_sprite_size()
        win_w = sprite_w + CANVAS_PADDING_SIDE * 2
        win_h = sprite_h + CANVAS_PADDING_TOP + CANVAS_PADDING_BOTTOM
        self.setFixedSize(win_w, win_h)

    def _restore_position(self) -> None:
        position_path = get_position_path()
        if position_path.is_file():
            try:
                saved = json.loads(position_path.read_text(encoding="utf-8"))
                self.move(int(saved["x"]), int(saved["y"]))
                return
            except (OSError, ValueError, KeyError):
                pass

        screen = QApplication.primaryScreen()
        if screen is None:
            return

        geom = screen.availableGeometry()
        feet_offset = self.height() - CANVAS_PADDING_BOTTOM
        x = geom.right() - self.width() - 16
        y = geom.bottom() - feet_offset - 12
        self.move(x, y)

    def _save_position(self) -> None:
        position_path = get_position_path()
        position_path.parent.mkdir(parents=True, exist_ok=True)
        pos = self.pos()
        position_path.write_text(
            json.dumps({"x": pos.x(), "y": pos.y()}),
            encoding="utf-8",
        )

    @property
    def is_running_subroutine(self) -> bool:
        """Whether a choreography subroutine is currently playing."""
        return bool(self._subroutine_steps)

    def handle_command(self, payload: dict[str, object]) -> None:
        """Apply an incoming JSON command from the Unix socket."""
        cmd = str(payload.get("cmd", ""))
        self._last_activity_ms = int(time.time() * 1000)

        if cmd == "quit":
            QApplication.quit()
            return

        if cmd == "clear":
            self._clear_bubble()
            return

        if cmd == "chat":
            self.open_chat_popup()
            return

        if cmd == "load_sprite":
            self._handle_load_sprite(payload)
            return

        if cmd == "subroutine":
            self._stop_walk()
            self._start_subroutine_command(payload)
            return

        if cmd == "goto":
            target_query = str(payload.get("target", "active")).strip() or "active"
            text = str(payload.get("text", "")).strip()
            self.walk_to_window(target_query, arrival_text=text)
            return

        if cmd == "roam":
            mode = str(payload.get("mode", "off")).strip().lower()
            if mode in ROAM_MODES:
                self._set_roam_mode(mode)
            return

        if cmd == "autonomous":
            mode = str(payload.get("mode", "quiet")).strip().lower()
            if mode in AUTONOMOUS_MODES:
                self._set_autonomous_mode(mode)
            return

        if cmd == "music_dance":
            self._toggle_dance_to_music(bool(payload.get("enabled", True)))
            return

        if cmd == "pose":
            pose = str(payload.get("pose", "idle"))
            duration_ms = int(payload.get("duration_ms", 0))
            is_hook = payload.get("source") == "hook"
            if is_hook and self._profile == "astra" and self._pose in ("headpat", "sitting_headpat"):
                return
            is_custom_pose = self._pose not in VALID_POSES
            if (is_hook or pose == "idle") and (
                self._bubble_text
                or self._subroutine_steps
                or self._walk_target is not None
                or (is_hook and pose == "idle" and is_custom_pose)
            ):
                return
            self._stop_subroutine(restore_home=True)
            self.set_pose(pose, duration_ms=duration_ms)
            return

        if cmd == "say":
            self._stop_subroutine(restore_home=True)
            text = str(payload.get("text", "")).strip()
            pose = str(payload.get("pose", "talking"))
            default_ms = max(4500, min(14000, 2800 + len(text) * 55))
            duration_ms = int(payload.get("duration_ms", default_ms))
            if text:
                self._show_bubble(text, duration_ms=duration_ms)
            self.set_pose(pose, duration_ms=duration_ms)
            self._trigger_hop()

    def _handle_load_sprite(self, payload: dict[str, object]) -> None:
        name = str(payload.get("name", "")).strip()
        raw_source = str(payload.get("source_path", "")).strip()
        if not name or not raw_source:
            return

        safe_name = "".join(ch for ch in name if ch.isalnum() or ch in ("_", "-"))
        source_path = Path(raw_source).expanduser()
        if not safe_name or not source_path.is_file():
            return

        out_path = get_custom_sprites_dir() / f"{safe_name}.png"
        if payload.get("slice", True):
            slice_single_sprite(source_path, out_path)
        else:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, out_path)

        pixmap = QPixmap(str(out_path))
        if pixmap.isNull():
            return

        self._sprites[safe_name] = pixmap
        self._mask_cache = {k: v for k, v in self._mask_cache.items() if k[0] != safe_name}
        self._last_mask_key = None

        old_bottom = self.y() + self.height()
        old_center_x = self.x() + self.width() // 2
        self._resize_to_sprite()
        self.move(old_center_x - self.width() // 2, old_bottom - self.height())

        text = str(payload.get("text", "")).strip()
        duration_ms = int(payload.get("duration_ms", 0) or 0)
        if text:
            default_ms = max(5500, min(16000, 3200 + len(text) * 55))
            say_ms = duration_ms if duration_ms > 0 else default_ms
            self._stop_subroutine(restore_home=True)
            self._show_bubble(text, duration_ms=say_ms)
            self.set_pose(safe_name, duration_ms=say_ms)
            self._trigger_hop()
        else:
            self.set_pose(safe_name, duration_ms=duration_ms)

    def _start_subroutine_command(self, payload: dict[str, object]) -> None:
        raw_steps = payload.get("steps")
        loop = bool(payload.get("loop", False))
        if raw_steps is not None:
            steps = parse_custom_steps(raw_steps)
        else:
            name = str(payload.get("name", "dance"))
            text = str(payload.get("text", "")).strip()
            steps = build_subroutine(name, text=text)
            if name == "rave" and "loop" not in payload:
                loop = True
        self.start_subroutine(steps, loop=loop)

    def start_subroutine(self, steps: list[SubroutineStep], loop: bool = False) -> None:
        """Begin playing a sequence of timed choreography steps."""
        if not steps:
            return

        self._stop_subroutine(restore_home=True)
        self._subroutine_steps = list(steps)
        self._subroutine_index = 0
        self._subroutine_home = QPoint(self.pos())
        self._subroutine_loop = loop
        self._subroutine_cycle = 0
        self._advance_subroutine()

    def _advance_subroutine(self) -> None:
        if self._subroutine_index >= len(self._subroutine_steps):
            if self._subroutine_loop and self._subroutine_steps:
                self._subroutine_index = 0
                self._subroutine_cycle += 1
            else:
                self._stop_subroutine(restore_home=True)
                self.set_pose("idle", duration_ms=0)
                return

        step = self._subroutine_steps[self._subroutine_index]
        self._subroutine_index += 1

        if self._subroutine_home is not None:
            self.move(self._subroutine_home.x() + step.dx, self._subroutine_home.y() + step.dy)

        if step.text is not None and self._subroutine_cycle == 0:
            remaining_ms = sum(s.duration_ms for s in self._subroutine_steps[self._subroutine_index - 1 :])
            self._show_bubble(step.text, duration_ms=max(remaining_ms + 1200, 3500))

        self.set_pose(step.pose, duration_ms=0)
        if step.hop:
            self._trigger_hop()

        self._subroutine_timer.start(step.duration_ms)

    def _stop_subroutine(self, restore_home: bool) -> None:
        self._subroutine_timer.stop()
        if restore_home and self._subroutine_home is not None:
            self.move(self._subroutine_home)
        self._subroutine_steps = []
        self._subroutine_index = 0
        self._subroutine_home = None
        self._subroutine_loop = False
        self._subroutine_cycle = 0

    def walk_to_window(self, query: str = "active", arrival_text: str = "") -> bool:
        """Find a matching X11 window on the current desktop and walk to perch on it."""
        windows, active_id = list_current_workspace_windows()
        target = find_target_window(windows, active_id, query=query)
        if target is None:
            return False

        screen = QApplication.primaryScreen()
        screen_w = screen.geometry().width() if screen is not None else 1920
        screen_h = screen.geometry().height() if screen is not None else 1200
        sprite_h = int(round(self._sprites["idle"].height() * self._scale))
        slot_spacing = 128
        seat_overlap = (
            (int(round(sprite_h * 0.06)) if self._profile == "neon" else -2)
            if "sitting" in self._sprites
            else 0
        )
        win_x, win_y, mode = compute_perch_position(
            target,
            pet_win_w=self.width(),
            pet_win_h=self.height(),
            sprite_h=sprite_h,
            screen_w=screen_w,
            screen_h=screen_h,
            seat_overlap_px=seat_overlap,
            sprite_bottom_margin_px=CANVAS_PADDING_BOTTOM,
            side=self._perch_side,
            slot_index=self._perch_slot,
            slot_spacing_px=slot_spacing,
        )
        self._last_followed_window_id = target.window_id
        self._last_followed_geom = (target.x, target.y, target.width, target.height)
        self.start_walk_to(
            QPoint(win_x, win_y),
            arrival_text=arrival_text,
            perch_on_top=(mode == "top"),
        )
        return True

    def start_walk_to(
        self,
        destination: QPoint,
        arrival_text: str = "",
        perch_on_top: bool = False,
    ) -> None:
        """Start stepping smoothly toward a target screen position."""
        self._stop_subroutine(restore_home=False)
        dx = destination.x() - self.x()
        dy = destination.y() - self.y()
        if math.hypot(dx, dy) < 20:
            self.move(destination)
            self._perched_on_top = perch_on_top
            if arrival_text:
                self.handle_command({"cmd": "say", "text": arrival_text, "pose": "talking"})
            else:
                self.set_pose(self._resting_pose(), duration_ms=0)
            return

        self._walk_target = destination
        self._walk_tick_count = 0
        self._walk_arrival_text = arrival_text
        self._walk_arrival_perched = perch_on_top
        self._walk_timer.start(WALK_TICK_MS)

    def _stop_walk(self) -> None:
        self._walk_timer.stop()
        self._walk_target = None
        self._walk_arrival_text = ""
        self._walk_arrival_perched = False

    def _tick_walk(self) -> None:
        if self._walk_target is None:
            self._walk_timer.stop()
            return

        dx = self._walk_target.x() - self.x()
        dy = self._walk_target.y() - self.y()
        dist = math.hypot(dx, dy)
        if dist <= WALK_STEP_PX:
            dest = self._walk_target
            arrival_text = self._walk_arrival_text
            perched = self._walk_arrival_perched
            self._stop_walk()
            self._perched_on_top = perched
            self.move(dest)
            self._save_position()
            self._trigger_hop()
            if arrival_text:
                self.handle_command({"cmd": "say", "text": arrival_text, "pose": "talking"})
            else:
                self.set_pose(self._resting_pose(), duration_ms=0)
            return

        step_x = int(round(dx / dist * WALK_STEP_PX))
        step_y = int(round(dy / dist * WALK_STEP_PX))
        self.move(self.x() + step_x, self.y() + step_y)
        self._walk_tick_count += 1
        if self._walk_tick_count % 4 == 1:
            stride_pose = "dance_left" if (self._walk_tick_count // 4) % 2 == 0 else "dance_right"
            self.set_pose(stride_pose, duration_ms=0)

    def _tick_window_roam(self) -> None:
        if (
            self._roam_mode == "off"
            or self._dragging
            or self._subroutine_steps
            or self._walk_target is not None
        ):
            return

        windows, active_id = list_current_workspace_windows()
        if not windows:
            return

        if self._roam_mode == "follow":
            if active_id is None:
                return
            active_win = find_target_window(windows, active_id, query="active")
            if active_win is None:
                return
            current_geom = (active_win.x, active_win.y, active_win.width, active_win.height)
            if (
                active_id == self._last_followed_window_id
                and self._last_followed_geom is not None
                and all(
                    abs(a - b) <= WINDOW_MOVE_THRESHOLD_PX
                    for a, b in zip(current_geom, self._last_followed_geom)
                )
            ):
                return
            self.walk_to_window("active")
            return

        if self._roam_mode == "roam":
            candidates = [w for w in windows if w.window_id != self._last_followed_window_id]
            pool = candidates or windows
            smaller = [w for w in pool if w.y >= 160]
            chosen = random.choice(smaller or pool)
            screen = QApplication.primaryScreen()
            screen_w = screen.geometry().width() if screen is not None else 1920
            screen_h = screen.geometry().height() if screen is not None else 1200
            sprite_h = int(round(self._sprites["idle"].height() * self._scale))
            slot_spacing = 128
            seat_overlap = (
            (int(round(sprite_h * 0.06)) if self._profile == "neon" else -2)
            if "sitting" in self._sprites
            else 0
        )
            win_x, win_y, mode = compute_perch_position(
                chosen,
                pet_win_w=self.width(),
                pet_win_h=self.height(),
                sprite_h=sprite_h,
                screen_w=screen_w,
                screen_h=screen_h,
                seat_overlap_px=seat_overlap,
                sprite_bottom_margin_px=CANVAS_PADDING_BOTTOM,
                side=self._perch_side,
                slot_index=self._perch_slot,
                slot_spacing_px=slot_spacing,
            )
            self._last_followed_window_id = chosen.window_id
            self.start_walk_to(QPoint(win_x, win_y), perch_on_top=(mode == "top"))

    def _set_roam_mode(self, mode: str) -> None:
        self._roam_mode = mode
        if mode == "off":
            self._roam_timer.stop()
            return

        interval = FOLLOW_POLL_MS if mode == "follow" else ROAM_INTERVAL_MS
        self._roam_timer.start(interval)

    def set_pose(self, pose: str, duration_ms: int = 0) -> None:
        """Switch displayed sprite pose with an optional auto-reset timer."""
        if pose not in self._sprites:
            pose = "idle"

        self._pose = pose
        if duration_ms > 0:
            self._pose_timer.start(duration_ms)
        else:
            self._pose_timer.stop()
        self._update_window_mask()
        self.update()

    def handle_pet_click(self) -> None:
        """React to a left-click headpat, stop a looping routine, or wake from sleepy."""
        self._last_activity_ms = int(time.time() * 1000)
        self._autonomous_state.record_user_interaction("headpat", time.monotonic())
        self._trigger_hop()

        if self._subroutine_loop:
            self._stop_subroutine(restore_home=True)
            record_interaction("headpat")
            self.set_pose("headpat", duration_ms=3200)
            return

        if self._pose == "sleepy":
            record_interaction("sleepy_tap")
            self.set_pose(self._resting_pose(), duration_ms=0)
            return

        record_interaction("headpat")
        self.set_pose("headpat", duration_ms=3200)

    def _resting_pose(self) -> str:
        if self._perched_on_top:
            if "sitting_2" in self._sprites:
                return "sitting_2"
            if "sitting" in self._sprites:
                return "sitting"
        return "idle"

    def _reset_pose_to_idle(self) -> None:
        self._pose = self._resting_pose()
        self._update_window_mask()
        self.update()

    def _show_bubble(self, text: str, duration_ms: int = 0) -> None:
        self._bubble_text = text
        append_bus_message(self._profile, text, kind="say")
        if duration_ms > 0:
            self._bubble_timer.start(duration_ms)
        else:
            self._bubble_timer.stop()
        self._sync_bubble_window()

    def _sync_bubble_window(self) -> None:
        if not self._bubble_text:
            self._bubble_window.hide()
            return
        self._bubble_window.show_for(self._bubble_text, self.geometry())

    def _clear_bubble(self) -> None:
        self._bubble_text = ""
        self._bubble_rect = QRectF()
        self._bubble_timer.stop()
        self._bubble_window.hide()
        self.update()

    def _trigger_hop(self) -> None:
        self._hop_px = 7
        self._hop_timer.start(160)
        self._update_window_mask()
        self.update()

    def _end_hop(self) -> None:
        self._hop_px = 0
        self._update_window_mask()
        self.update()

    def _tick_bob(self) -> None:
        now_ms = int(time.time() * 1000)
        if (
            self._pose in ("idle", "sitting", "sitting_2")
            and now_ms - self._last_activity_ms >= SLEEP_IDLE_MS
        ):
            self._pose = "sleepy"

        self._bob_tick_count += 1
        if self._pose == "sitting":
            if self._bob_tick_count % 2 == 0:
                self._bob_step = 1 - self._bob_step
        else:
            self._bob_step = 1 - self._bob_step
        self._update_window_mask()
        self.update()

    def _resolved_pose_name(self) -> str:
        if self._perched_on_top:
            if self._pose == "idle":
                return self._resting_pose()
            seated = f"sitting_{self._pose}"
            if seated in self._sprites:
                return seated
        return self._pose if self._pose in self._sprites else "idle"

    def _displayed_pixmap(self) -> QPixmap:
        return self._sprites[self._resolved_pose_name()]

    def _sprite_rect(self) -> QRectF:
        resolved = self._resolved_pose_name()
        pixmap = self._sprites[resolved]
        sprite_w = int(round(pixmap.width() * self._scale))
        sprite_h = int(round(pixmap.height() * self._scale))
        x = (self.width() - sprite_w) / 2
        is_seated = resolved.startswith("sitting")
        bob_offset = (1 if self._bob_step else 0) if is_seated else (2 if self._bob_step else 0)
        y = self.height() - sprite_h - CANVAS_PADDING_BOTTOM - bob_offset - self._hop_px
        return QRectF(x, y, sprite_w, sprite_h)

    def showEvent(self, event) -> None:
        """Apply X11 sticky-workspace state once the native window is mapped."""
        super().showEvent(event)
        QTimer.singleShot(80, self._sync_sticky_state)

    def _sync_sticky_state(self) -> None:
        wid = int(self.winId())
        apply_sticky_all_workspaces(wid, self._all_workspaces)
        strip_take_focus_protocol(wid)
        self._bubble_window.set_all_workspaces(self._all_workspaces)

    def paintEvent(self, _event) -> None:
        """Render the current sprite pose."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        sprite_rect = self._sprite_rect()
        pixmap = self._displayed_pixmap()
        painter.drawPixmap(sprite_rect.toRect(), pixmap)

    def _sprite_alpha_region(self, pose_name: str, sprite_w: int, sprite_h: int) -> QRegion:
        cache_key = (pose_name, self._scale)
        cached = self._mask_cache.get(cache_key)
        if cached is not None:
            return cached

        scaled = self._sprites[pose_name].scaled(
            sprite_w,
            sprite_h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        region = QRegion(scaled.mask())
        if region.isEmpty():
            region = QRegion(0, 0, sprite_w, sprite_h)
        self._mask_cache[cache_key] = region
        return region

    def _update_window_mask(self) -> None:
        resolved = self._resolved_pose_name()
        sprite_rect = self._sprite_rect()
        sx = int(round(sprite_rect.x()))
        sy = int(round(sprite_rect.y()))
        sw = int(round(sprite_rect.width()))
        sh = int(round(sprite_rect.height()))

        mask_key = (resolved, self._scale, sx, sy)
        if mask_key == self._last_mask_key:
            return

        self._last_mask_key = mask_key
        region = self._sprite_alpha_region(resolved, sw, sh).translated(sx, sy)
        self.setMask(region)

    def moveEvent(self, event) -> None:
        """Keep the separate speech bubble anchored to the pet when moving."""
        super().moveEvent(event)
        if self._bubble_text:
            self._sync_bubble_window()

    def mousePressEvent(self, event) -> None:
        """Start dragging or handle bubble dismissal, context menu, middle/triple click."""
        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            return

        if event.button() == Qt.MouseButton.MiddleButton:
            self.trigger_autonomous_now()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        local_pos = event.position()
        if self._bubble_text and self._bubble_rect.contains(local_pos):
            self._clear_bubble()
            return

        if self._double_click_timer.isActive():
            self._double_click_timer.stop()
            self._press_global = None
            self._press_window_pos = None
            self._dragging = False
            self.trigger_autonomous_now()
            return

        self._press_global = event.globalPosition().toPoint()
        self._press_window_pos = self.pos()
        self._dragging = False

    def mouseMoveEvent(self, event) -> None:
        """Move the window smoothly while dragging with the left button."""
        if self._press_global is None or self._press_window_pos is None:
            return

        delta = event.globalPosition().toPoint() - self._press_global
        if not self._dragging and (abs(delta.x()) + abs(delta.y()) >= DRAG_THRESHOLD_PX):
            self._stop_subroutine(restore_home=False)
            self._stop_walk()
            self._perched_on_top = False
            self._dragging = True

        if self._dragging:
            self.move(self._press_window_pos + delta)

    def mouseReleaseEvent(self, event) -> None:
        """Save position after drag, or trigger a headpat/poke on a short click."""
        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._dragging:
            self._save_position()
        elif self._press_global is not None:
            self.handle_pet_click()

        self._press_global = None
        self._press_window_pos = None
        self._dragging = False

    def mouseDoubleClickEvent(self, event) -> None:
        """Delay mini-chat popup briefly so a third click can trigger autonomous triage."""
        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._bubble_text and self._bubble_rect.contains(event.position()):
            return

        self._double_click_timer.start(240)

    def closeEvent(self, event) -> None:
        """Close auxiliary windows and stop background audio monitor when exiting."""
        self._stop_music_worker()
        self._bubble_window.close()
        self._chat_popup.close()
        super().closeEvent(event)

    def open_chat_popup(self) -> None:
        """Show the mini-chat input near the pet."""
        self._chat_popup.open_near(self.geometry())

    def _on_chat_submitted(self, text: str, include_screenshot: bool) -> None:
        if self._chat_worker is not None and self._chat_worker.isRunning():
            return

        self._autonomous_state.record_user_interaction("mini_chat", time.monotonic())
        append_bus_message("user", text, target=self._profile, kind="chat")

        screenshot_path: Path | None = None
        if include_screenshot:
            try:
                screenshot_path = capture_screen_screenshot()
            except RuntimeError as err:
                self.handle_command({"cmd": "say", "text": str(err), "pose": "talking"})
                return

        self._chat_popup.set_busy(True)
        self._stop_subroutine(restore_home=True)
        self._show_bubble("Looking at screen..." if screenshot_path is not None else "...", duration_ms=0)
        self.set_pose("thinking", duration_ms=0)

        worker = AgyChatWorker(
            text,
            screenshot_path=screenshot_path,
            recent_pet_remarks=self._autonomous_state.recent_remarks(),
            profile=self._profile,
            parent=self,
        )
        worker.delivered_to_inbox.connect(self._on_chat_delivered_to_inbox)
        worker.replied.connect(self._on_chat_replied)
        worker.failed.connect(self._on_chat_failed)
        worker.finished.connect(self._on_chat_finished)
        self._chat_worker = worker
        worker.start()

    def _on_chat_delivered_to_inbox(self) -> None:
        self._bubble_timer.start(20000)
        self.set_pose("thinking", duration_ms=20000)

    def _on_chat_replied(self, reply: str) -> None:
        duration_ms = max(6000, min(22000, 3500 + len(reply) * 65))
        self.handle_command(
            {"cmd": "say", "text": reply, "pose": "talking", "duration_ms": duration_ms}
        )

    def _on_chat_failed(self, error: str) -> None:
        self.handle_command(
            {"cmd": "say", "text": f"Chat error: {error}", "pose": "talking", "duration_ms": 9000}
        )

    def _on_chat_finished(self) -> None:
        self._chat_popup.set_busy(False)
        self._chat_worker = None

    def _reset_chat_session(self) -> None:
        clear_chat_conversation_id()
        self.handle_command(
            {"cmd": "say", "text": "Fresh chat session ready.", "pose": "talking"}
        )

    def _show_context_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)

        chat_action = QAction("Chat with Neon", menu)
        chat_action.triggered.connect(self.open_chat_popup)
        menu.addAction(chat_action)

        reset_chat_action = QAction("New Chat Session", menu)
        reset_chat_action.triggered.connect(self._reset_chat_session)
        if self._profile not in ("astra", "claude"):
            menu.addAction(reset_chat_action)
        menu.addSeparator()

        top_action = QAction("Always on Top", menu, checkable=True)
        top_action.setChecked(self._always_on_top)
        top_action.triggered.connect(self._toggle_always_on_top)
        menu.addAction(top_action)

        sticky_action = QAction("All Workspaces", menu, checkable=True)
        sticky_action.setChecked(self._all_workspaces)
        sticky_action.triggered.connect(self._toggle_all_workspaces)
        menu.addAction(sticky_action)

        music_action = QAction("Dance to Music", menu, checkable=True)
        music_action.setChecked(self._dance_to_music)
        music_action.triggered.connect(self._toggle_dance_to_music)
        menu.addAction(music_action)

        roam_menu = menu.addMenu("Window Roaming")
        for label, mode in (
            ("Off", "off"),
            ("Follow Active Window", "follow"),
            ("Roam Windows", "roam"),
        ):
            action = QAction(label, roam_menu, checkable=True)
            action.setChecked(self._roam_mode == mode)
            action.triggered.connect(lambda _checked=False, m=mode: self._set_roam_mode(m))
            roam_menu.addAction(action)

        if self._profile != "claude":
            auto_menu = menu.addMenu("Autonomous")
            for label, mode in (
                ("Off", "off"),
                ("Quiet (local)" if self._profile == "astra" else "Quiet (titles & time)", "quiet"),
                ("Vision (+ screenshot)", "vision"),
            ):
                action = QAction(label, auto_menu, checkable=True)
                action.setChecked(self._autonomous_state.mode == mode)
                action.triggered.connect(lambda _checked=False, m=mode: self._set_autonomous_mode(m))
                auto_menu.addAction(action)
            auto_menu.addSeparator()
            trigger_now_action = QAction("Trigger Now", auto_menu)
            trigger_now_action.triggered.connect(lambda _checked=False: self.trigger_autonomous_now())
            auto_menu.addAction(trigger_now_action)

        sub_menu = menu.addMenu("Subroutines")
        if self._subroutine_steps:
            stop_action = QAction("Stop Routine", sub_menu)
            stop_action.triggered.connect(self._stop_routine_and_rest)
            sub_menu.addAction(stop_action)
            sub_menu.addSeparator()
        for routine in SUBROUTINE_NAMES:
            action = QAction(routine, sub_menu)
            action.triggered.connect(
                lambda _checked=False, r=routine: self.start_subroutine(
                    build_subroutine(r),
                    loop=(r == "rave"),
                )
            )
            sub_menu.addAction(action)

        pose_menu = menu.addMenu("Pose")
        for pose in VALID_POSES:
            action = QAction(pose, pose_menu)
            action.triggered.connect(lambda _checked=False, p=pose: self.set_pose(p, duration_ms=0))
            pose_menu.addAction(action)

        scale_menu = menu.addMenu("Size")
        for label, value in (("Small (60%)", 0.6), ("Normal (75%)", 0.75), ("Large (100%)", 1.0)):
            action = QAction(label, scale_menu)
            action.triggered.connect(lambda _checked=False, s=value: self._set_scale(s))
            scale_menu.addAction(action)

        menu.addSeparator()
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(QApplication.quit)
        menu.addAction(quit_action)

        menu.exec(global_pos)

    def _stop_routine_and_rest(self) -> None:
        self._music_dancing = False
        self._stop_subroutine(restore_home=True)
        self.set_pose(self._resting_pose(), duration_ms=0)

    def _toggle_always_on_top(self, checked: bool) -> None:
        self._always_on_top = checked
        pos = self.pos()
        self._configure_window()
        self.move(pos)
        self.show()

    def _toggle_all_workspaces(self, checked: bool) -> None:
        self._all_workspaces = checked
        self._sync_sticky_state()

    def _set_scale(self, scale: float) -> None:
        old_bottom = self.y() + self.height()
        old_center_x = self.x() + self.width() // 2
        self._scale = scale
        self._mask_cache.clear()
        self._resize_to_sprite()
        self.move(old_center_x - self.width() // 2, old_bottom - self.height())
        self._save_position()
        self._update_window_mask()
        self.update()

    def _set_autonomous_mode(self, mode: str) -> None:
        if self._profile == "claude":
            return
        self._autonomous_state.set_mode(mode)
        if mode == "off":
            self._autonomous_timer.stop()
            return
        if not self._autonomous_timer.isActive():
            self._autonomous_timer.start(POLL_INTERVAL_MS)

    def trigger_autonomous_now(self) -> None:
        """Manually trigger Layer 2 autonomous triage with quick visual feedback."""
        self._trigger_hop()
        if self._profile == "claude":
            return
        if not self._subroutine_steps and not self._bubble_text:
            self.set_pose("thinking", duration_ms=10000)
        self._tick_autonomous(force=True)

    def _tick_autonomous(self, force: bool = False) -> None:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return

        if self._autonomous_worker is not None and self._autonomous_worker.isRunning():
            return

        if self._chat_worker is not None and self._chat_worker.isRunning():
            return

        is_busy = bool(
            self._bubble_text
            or self._subroutine_steps
            or self._walk_target is not None
            or (self._profile == "astra" and self._pose not in ("idle", "sitting", "sitting_2", "sleepy"))
            or self._pose in ("working", "thinking", "sitting_working", "sitting_thinking")
        )
        windows, active_id = list_current_workspace_windows()
        active_win = next((win for win in windows if win.window_id == active_id), None)
        now = time.monotonic()
        if active_win is not None:
            self._autonomous_state.observe_window(active_win.title, now)

        fullscreen = is_window_fullscreen(active_id)
        if not force and not self._autonomous_state.should_trigger(
            now,
            is_fullscreen=fullscreen,
            is_agent_busy=is_busy,
        ):
            return

        screenshot_path: Path | None = None
        if self._autonomous_state.mode == "vision":
            try:
                screenshot_path = capture_screen_screenshot()
            except RuntimeError:
                screenshot_path = None

        context = self._autonomous_state.build_context(now, datetime.now())
        available_poses = sorted(
            pose for pose in self._sprites if not pose.startswith(("dance_", "rave_"))
        )
        if self._profile == "astra" and self._autonomous_state.mode != "vision":
            self._on_autonomous_decided(astra_reaction(context, force=force))
            return
        worker = AutonomousTriageWorker(
            context,
            available_poses,
            screenshot_path=screenshot_path,
            parent=self,
            profile=self._profile,
        )
        worker.decided.connect(self._on_autonomous_decided)
        worker.finished.connect(self._on_autonomous_finished)
        self._autonomous_worker = worker
        worker.start()

    def _on_autonomous_decided(self, decision: TriageDecision) -> None:
        self._autonomous_state.mark_triaged(time.monotonic(), decision)
        ts = datetime.now().strftime("%H:%M:%S")
        print(
            f"[autonomous {ts}] action={decision.action} pose={decision.pose} "
            f"subroutine={decision.subroutine} text={decision.text!r}",
            flush=True,
        )
        if decision.action == "SKIP":
            return

        if decision.action == "POSE" and decision.pose:
            self.set_pose(decision.pose, duration_ms=8000 if self._profile == "astra" else 0)
            return

        if decision.action == "SUBROUTINE" and decision.subroutine in SUBROUTINE_NAMES:
            steps = build_subroutine(decision.subroutine, text=decision.text or "")
            self.start_subroutine(steps, loop=False)
            return

        if decision.action == "SAY" and decision.text:
            pose = decision.pose or "talking"
            duration_ms = max(6000, min(18000, 3500 + len(decision.text) * 65))
            self.handle_command(
                {"cmd": "say", "text": decision.text, "pose": pose, "duration_ms": duration_ms}
            )

    def _on_autonomous_finished(self) -> None:
        self._autonomous_worker = None

    def _start_music_worker(self) -> None:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or not self._dance_to_music:
            return
        if self._music_worker is not None and self._music_worker.isRunning():
            return
        worker = MusicBeatWorker(parent=self)
        worker.beat_state_changed.connect(self._on_music_beat_state)
        self._music_worker = worker
        worker.start()

    def _stop_music_worker(self) -> None:
        worker = self._music_worker
        self._music_worker = None
        if worker is not None:
            worker.stop()
            worker.wait(1500)

    def _toggle_dance_to_music(self, enabled: bool) -> None:
        self._dance_to_music = enabled
        if not enabled:
            self._stop_music_worker()
            if self._music_dancing:
                self._stop_routine_and_rest()
            return
        self._start_music_worker()

    def _on_music_beat_state(self, is_music: bool, bpm: float) -> None:
        if not self._dance_to_music:
            return

        if not is_music:
            if self._music_dancing:
                self._music_dancing = False
                self._stop_subroutine(restore_home=True)
                self.set_pose(self._resting_pose(), duration_ms=0)
            return

        if self._chat_worker is not None and self._chat_worker.isRunning():
            return

        if self._walk_target is not None:
            return

        if self._subroutine_steps and not self._music_dancing:
            return

        _, active_id = list_current_workspace_windows()
        if is_window_fullscreen(active_id):
            return

        step_ms = bpm_to_rave_step_ms(bpm)
        self._music_dancing = True
        steps = build_subroutine("rave", silent=True, step_ms=step_ms)
        if self._subroutine_steps:
            self._subroutine_steps = steps
            self._subroutine_loop = True
            return
        self.start_subroutine(steps, loop=True)


class CommandSocketServer:
    """Non-blocking Unix domain socket listener wired into the Qt event loop."""

    def __init__(self, socket_path: Path, on_command: Callable[[dict[str, object]], None]) -> None:
        self._path = socket_path
        self._on_command = on_command
        remove_if_exists(socket_path)

        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(str(socket_path))
        os.chmod(socket_path, 0o600)
        self._sock.listen(8)
        self._sock.setblocking(False)

        self._notifier = QSocketNotifier(
            self._sock.fileno(),
            QSocketNotifier.Type.Read,
        )
        self._notifier.activated.connect(self._accept_pending)

    def _accept_pending(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except BlockingIOError:
                return

            with conn:
                conn.settimeout(0.5)
                chunks: list[bytes] = []
                while True:
                    data = conn.recv(4096)
                    if not data:
                        break
                    chunks.append(data)

            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            for line in raw.splitlines():
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    self._on_command(payload)

    def close(self) -> None:
        """Close the socket and remove its filesystem entry."""
        self._notifier.setEnabled(False)
        self._sock.close()
        remove_if_exists(self._path)


if __name__ == "__main__":
    try:
        main()
    except ValueError as err:
        print(err, file=sys.stderr)
        sys.exit(1)
