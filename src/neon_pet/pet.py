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
from collections.abc import Callable

from PyQt6.QtGui import QPen
from PyQt6.QtGui import QFont
from PyQt6.QtGui import QBrush
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QAction
from PyQt6.QtGui import QPixmap
from PyQt6.QtGui import QPainter
from PyQt6.QtGui import QPolygonF
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QRectF
from PyQt6.QtCore import QPoint
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import QPointF
from PyQt6.QtCore import QSocketNotifier
from PyQt6.QtWidgets import QMenu
from PyQt6.QtWidgets import QWidget
from PyQt6.QtWidgets import QApplication

from neon_pet.paths import get_data_dir
from neon_pet.paths import get_pid_path
from neon_pet.paths import get_socket_path
from neon_pet.paths import get_position_path
from neon_pet.subroutines import SubroutineStep
from neon_pet.subroutines import SUBROUTINE_NAMES
from neon_pet.subroutines import build_subroutine
from neon_pet.subroutines import parse_custom_steps
from neon_pet.paths import get_interactions_path
from neon_pet.windows import find_target_window
from neon_pet.windows import compute_perch_position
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
    "dance_left",
    "dance_right",
    "dance_jump",
    "dance_cheer",
)
BUBBLE_MAX_WIDTH = 270
BUBBLE_PADDING_X = 14
BUBBLE_PADDING_Y = 10
BUBBLE_GAP = 14
CANVAS_PADDING_TOP = 140
CANVAS_PADDING_SIDE = 60
DRAG_THRESHOLD_PX = 6
SLEEP_IDLE_MS = 10 * 60 * 1000
WALK_STEP_PX = 26
WALK_TICK_MS = 50
FOLLOW_POLL_MS = 2000
ROAM_INTERVAL_MS = 20000
ROAM_MODES = ("off", "follow", "roam")


def main() -> None:
    """Parse arguments, initialize Qt application, and run the desktop pet."""
    parser = argparse.ArgumentParser(description="Run the Neon desktop pet.")
    parser.add_argument(
        "--sprites",
        type=Path,
        default=get_default_sprites_dir(),
        help="Directory containing pose PNG files.",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=0.75,
        help="Initial sprite scale multiplier.",
    )
    args = parser.parse_args()

    get_data_dir().mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)

    pet = NeonPetWindow(sprites_dir=args.sprites, scale=args.scale)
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


def load_sprites(sprites_dir: Path) -> dict[str, QPixmap]:
    """
    Load all pose PNGs from disk.

    Args:
        sprites_dir: Folder containing `<pose>.png` files.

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


class NeonPetWindow(QWidget):
    """Frameless transparent always-on-top window rendering the sprite and speech bubble."""

    def __init__(self, sprites_dir: Path, scale: float = 0.75) -> None:
        super().__init__()
        self._sprites = load_sprites(sprites_dir)
        self._scale = scale
        self._pose = "idle"
        self._bubble_text = ""
        self._bubble_rect = QRectF()
        self._always_on_top = True
        self._all_workspaces = True
        self._roam_mode = "follow"
        self._last_followed_window_id: int | None = None
        self._perched_on_top = False
        self._walk_arrival_perched = False
        self._bob_step = 0
        self._bob_tick_count = 0
        self._hop_px = 0
        self._last_activity_ms = int(time.time() * 1000)

        self._press_global: QPoint | None = None
        self._press_window_pos: QPoint | None = None
        self._dragging = False
        self._subroutine_steps: list[SubroutineStep] = []
        self._subroutine_index = 0
        self._subroutine_home: QPoint | None = None
        self._walk_target: QPoint | None = None
        self._walk_tick_count = 0
        self._walk_arrival_text = ""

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

        self._configure_window()
        self._resize_to_sprite()
        self._restore_position()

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
        )
        if not self._always_on_top:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint

        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setWindowTitle("Neon Pet")

    def _max_sprite_size(self) -> tuple[int, int]:
        max_w = max(pix.width() for pix in self._sprites.values())
        max_h = max(pix.height() for pix in self._sprites.values())
        return int(round(max_w * self._scale)), int(round(max_h * self._scale))

    def _resize_to_sprite(self) -> None:
        sprite_w, sprite_h = self._max_sprite_size()
        win_w = max(sprite_w + CANVAS_PADDING_SIDE * 2, BUBBLE_MAX_WIDTH + 24)
        win_h = sprite_h + CANVAS_PADDING_TOP + 20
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
        x = geom.right() - self.width() - 16
        y = geom.bottom() - self.height() - 12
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

        if cmd == "pose":
            pose = str(payload.get("pose", "idle"))
            duration_ms = int(payload.get("duration_ms", 0))
            is_hook = payload.get("source") == "hook"
            if (is_hook or pose == "idle") and (
                self._bubble_text or self._subroutine_steps or self._walk_target is not None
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
                self._bubble_text = text
                self._bubble_timer.start(duration_ms)
            self.set_pose(pose, duration_ms=duration_ms)
            self._trigger_hop()

    def _start_subroutine_command(self, payload: dict[str, object]) -> None:
        raw_steps = payload.get("steps")
        if raw_steps is not None:
            steps = parse_custom_steps(raw_steps)
        else:
            name = str(payload.get("name", "dance"))
            text = str(payload.get("text", "")).strip()
            steps = build_subroutine(name, text=text)
        self.start_subroutine(steps)

    def start_subroutine(self, steps: list[SubroutineStep]) -> None:
        """Begin playing a sequence of timed choreography steps."""
        if not steps:
            return

        self._stop_subroutine(restore_home=True)
        self._subroutine_steps = list(steps)
        self._subroutine_index = 0
        self._subroutine_home = QPoint(self.pos())
        self._advance_subroutine()

    def _advance_subroutine(self) -> None:
        if self._subroutine_index >= len(self._subroutine_steps):
            self._stop_subroutine(restore_home=True)
            self.set_pose("idle", duration_ms=0)
            return

        step = self._subroutine_steps[self._subroutine_index]
        self._subroutine_index += 1

        if self._subroutine_home is not None:
            self.move(self._subroutine_home.x() + step.dx, self._subroutine_home.y() + step.dy)

        if step.text is not None:
            remaining_ms = sum(s.duration_ms for s in self._subroutine_steps[self._subroutine_index - 1 :])
            self._bubble_text = step.text
            self._bubble_timer.start(max(remaining_ms + 1200, 3500))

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
        seat_overlap = int(round(sprite_h * 0.06)) if "sitting" in self._sprites else 0
        win_x, win_y, mode = compute_perch_position(
            target,
            pet_win_w=self.width(),
            pet_win_h=self.height(),
            sprite_h=sprite_h,
            screen_w=screen_w,
            screen_h=screen_h,
            seat_overlap_px=seat_overlap,
        )
        self._last_followed_window_id = target.window_id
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
            if active_id is None or active_id == self._last_followed_window_id:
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
            seat_overlap = int(round(sprite_h * 0.06)) if "sitting" in self._sprites else 0
            win_x, win_y, mode = compute_perch_position(
                chosen,
                pet_win_w=self.width(),
                pet_win_h=self.height(),
                sprite_h=sprite_h,
                screen_w=screen_w,
                screen_h=screen_h,
                seat_overlap_px=seat_overlap,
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
        self.update()

    def handle_pet_click(self) -> None:
        """React to a left-click headpat, poke, or sleepy wake-up."""
        self._last_activity_ms = int(time.time() * 1000)
        self._trigger_hop()

        if self._pose == "sleepy":
            record_interaction("sleepy_tap")
            self.set_pose("idle", duration_ms=0)
            return

        if self._pose in ("working", "thinking"):
            record_interaction("poke", self._pose)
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
        self.update()

    def _clear_bubble(self) -> None:
        self._bubble_text = ""
        self._bubble_rect = QRectF()
        self._bubble_timer.stop()
        self.update()

    def _trigger_hop(self) -> None:
        self._hop_px = 7
        self._hop_timer.start(160)
        self.update()

    def _end_hop(self) -> None:
        self._hop_px = 0
        self.update()

    def _tick_bob(self) -> None:
        now_ms = int(time.time() * 1000)
        if self._pose == "idle" and now_ms - self._last_activity_ms >= SLEEP_IDLE_MS:
            self._pose = "sleepy"

        self._bob_tick_count += 1
        if self._pose == "sitting":
            if self._bob_tick_count % 2 == 0:
                self._bob_step = 1 - self._bob_step
        else:
            self._bob_step = 1 - self._bob_step
        self.update()

    def _displayed_pixmap(self) -> QPixmap:
        return self._sprites.get(self._pose, self._sprites["idle"])

    def _sprite_rect(self) -> QRectF:
        pixmap = self._displayed_pixmap()
        sprite_w = int(round(pixmap.width() * self._scale))
        sprite_h = int(round(pixmap.height() * self._scale))
        x = (self.width() - sprite_w) / 2
        bob_offset = (
            (1 if self._bob_step else 0)
            if self._pose in ("sitting", "sitting_2")
            else (2 if self._bob_step else 0)
        )
        y = self.height() - sprite_h - 12 - bob_offset - self._hop_px
        return QRectF(x, y, sprite_w, sprite_h)

    def showEvent(self, event) -> None:
        """Apply X11 sticky-workspace state once the native window is mapped."""
        super().showEvent(event)
        QTimer.singleShot(80, self._sync_sticky_state)

    def _sync_sticky_state(self) -> None:
        apply_sticky_all_workspaces(int(self.winId()), self._all_workspaces)

    def paintEvent(self, _event) -> None:
        """Render the current sprite pose and speech bubble."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        sprite_rect = self._sprite_rect()
        pixmap = self._displayed_pixmap()
        painter.drawPixmap(sprite_rect.toRect(), pixmap)

        if self._bubble_text:
            self._draw_bubble(painter, sprite_rect)

    def _draw_bubble(self, painter: QPainter, sprite_rect: QRectF) -> None:
        font = QFont("Sans Serif", 10)
        painter.setFont(font)
        metrics = painter.fontMetrics()

        max_text_w = BUBBLE_MAX_WIDTH - BUBBLE_PADDING_X * 2
        text_flags = int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap)
        bound = metrics.boundingRect(0, 0, max_text_w, 300, text_flags, self._bubble_text)

        box_w = min(BUBBLE_MAX_WIDTH, bound.width() + BUBBLE_PADDING_X * 2 + 4)
        box_h = bound.height() + BUBBLE_PADDING_Y * 2
        box_x = max(8.0, min(self.width() - box_w - 8.0, sprite_rect.center().x() - box_w / 2))
        box_y = max(6.0, sprite_rect.top() - box_h - BUBBLE_GAP)
        rect = QRectF(box_x, box_y, box_w, box_h)
        self._bubble_rect = rect

        painter.setBrush(QBrush(QColor(20, 20, 32, 235)))
        painter.setPen(QPen(QColor(94, 234, 212, 220), 1.6))
        painter.drawRoundedRect(rect, 11.0, 11.0)

        tail_x = sprite_rect.center().x()
        tail = QPolygonF(
            [
                QPointF(tail_x - 6, rect.bottom() - 1),
                QPointF(tail_x + 6, rect.bottom() - 1),
                QPointF(tail_x, rect.bottom() + 8),
            ]
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(tail)

        text_rect = rect.adjusted(
            BUBBLE_PADDING_X,
            BUBBLE_PADDING_Y,
            -BUBBLE_PADDING_X,
            -BUBBLE_PADDING_Y,
        )
        painter.setPen(QPen(QColor(240, 245, 255)))
        painter.drawText(text_rect, text_flags, self._bubble_text)

    def mousePressEvent(self, event) -> None:
        """Start dragging or handle bubble dismissal and context menu."""
        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        local_pos = event.position()
        if self._bubble_text and self._bubble_rect.contains(local_pos):
            self._clear_bubble()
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

    def _show_context_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)

        top_action = QAction("Always on Top", menu, checkable=True)
        top_action.setChecked(self._always_on_top)
        top_action.triggered.connect(self._toggle_always_on_top)
        menu.addAction(top_action)

        sticky_action = QAction("All Workspaces", menu, checkable=True)
        sticky_action.setChecked(self._all_workspaces)
        sticky_action.triggered.connect(self._toggle_all_workspaces)
        menu.addAction(sticky_action)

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

        sub_menu = menu.addMenu("Subroutines")
        for routine in SUBROUTINE_NAMES:
            action = QAction(routine, sub_menu)
            action.triggered.connect(
                lambda _checked=False, r=routine: self.start_subroutine(build_subroutine(r))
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
        self._resize_to_sprite()
        self.move(old_center_x - self.width() // 2, old_bottom - self.height())
        self._save_position()
        self.update()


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
