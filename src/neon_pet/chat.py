"""Mini-chat popup, screen capture, and background agy runner for Neon Pet."""

from __future__ import annotations

import os
import fcntl
import hashlib
from uuid import UUID
import sys
import json
import time
import shutil
import socket
import subprocess
from pathlib import Path

from PyQt6.QtGui import QPen
from PyQt6.QtGui import QBrush
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QPainter
from PyQt6.QtCore import Qt
from PyQt6.QtCore import QRect
from PyQt6.QtCore import QRectF
from PyQt6.QtCore import QThread
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QWidget
from PyQt6.QtWidgets import QLineEdit
from PyQt6.QtWidgets import QHBoxLayout
from PyQt6.QtWidgets import QPushButton
from PyQt6.QtWidgets import QVBoxLayout
from PyQt6.QtWidgets import QApplication

from neon_pet.paths import get_data_dir
from neon_pet.bus import read_bus_messages
from neon_pet.paths import get_screenshots_dir
from neon_pet.paths import get_chat_session_path
from neon_pet.paths import get_inbox_socket_path
from neon_pet.paths import get_active_conversation_path

MAX_KEPT_SCREENSHOTS = 10
AGY_TIMEOUT_SECONDS = 180
SUMMARY_TIMEOUT_SECONDS = 45
DEFAULT_SUMMARY_MODEL = "Gemini Hydrogen (Low)"
CHAT_POPUP_WIDTH = 320


def load_active_conversation_id() -> str | None:
    """Load the most recently active Antigravity conversation ID recorded by the hook."""
    path = get_active_conversation_path()
    if not path.is_file():
        return None

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    conv_id = str(data.get("conversation_id", "")).strip() if isinstance(data, dict) else ""
    return conv_id or None


def resolve_target_conversation_id() -> tuple[str | None, bool]:
    """
    Pick the conversation ID for mini-chat `--resume`.

    Returns:
        Tuple of `(conversation_id, is_active_session)`.
    """
    active = load_active_conversation_id()
    if active is not None:
        return active, True

    return load_chat_conversation_id(), False


def try_deliver_to_inbox(
    message: str,
    screenshot_path: Path | None = None,
    screen_summary: str | None = None,
    recent_pet_remarks: list[dict[str, object]] | None = None,
    socket_path: Path | None = None,
) -> bool:
    """
    Deliver a mini-chat message directly to a live session inbox listener when running.

    Args:
        message: User message text.
        screenshot_path: Optional captured screenshot path.
        screen_summary: Optional short text summary of the screenshot.
        recent_pet_remarks: Optional recent autonomous bubble texts shown by the pet.
        socket_path: Optional override for the inbox Unix socket path.

    Returns:
        True when a live session listener accepted the message, False otherwise.
    """
    target = socket_path if socket_path is not None else get_inbox_socket_path()
    if not target.exists():
        return False

    payload: dict[str, object] = {
        "at": int(time.time() * 1000),
        "message": message,
        "screenshot": str(screenshot_path) if screenshot_path is not None else None,
        "screen_summary": screen_summary,
    }
    if recent_pet_remarks:
        payload["recent_pet_remarks"] = recent_pet_remarks
    recent_bus = read_bus_messages(limit=6)
    if recent_bus:
        payload["recent_bus"] = recent_bus
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(0.35)
            client.connect(str(target))
            client.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        return True
    except OSError:
        return False


def wait_for_inbox_message(socket_path: Path | None = None) -> dict[str, object]:
    """
    Bind the session inbox Unix socket, wait for one mini-chat message, and return it.

    Args:
        socket_path: Optional override for the inbox Unix socket path.

    Returns:
        Parsed JSON payload sent by the desktop pet mini-chat.
    """
    target = socket_path if socket_path is not None else get_inbox_socket_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.unlink()
    except FileNotFoundError:
        pass

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(target))
        os.chmod(target, 0o600)
        server.listen(4)
        conn, _ = server.accept()
        with conn:
            chunks: list[bytes] = []
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                chunks.append(data)
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        return json.loads(raw)
    finally:
        server.close()
        try:
            target.unlink()
        except FileNotFoundError:
            pass


def main_wait_inbox() -> None:
    """CLI entrypoint that blocks until one mini-chat message arrives and prints it as JSON."""
    payload = wait_for_inbox_message()
    print(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()


def load_chat_conversation_id() -> str | None:
    """Load the saved mini-chat conversation ID from disk, if present."""
    path = get_chat_session_path()
    if not path.is_file():
        return None

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    conv_id = str(data.get("conversation_id", "")).strip() if isinstance(data, dict) else ""
    return conv_id or None


def save_chat_conversation_id(conversation_id: str) -> None:
    """Persist the active mini-chat conversation ID."""
    path = get_chat_session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"conversation_id": conversation_id}),
        encoding="utf-8",
    )


def clear_chat_conversation_id() -> None:
    """Remove the persisted mini-chat conversation ID so the next message starts fresh."""
    try:
        get_chat_session_path().unlink()
    except FileNotFoundError:
        pass


def capture_screen_screenshot(output_dir: Path | None = None) -> Path:
    """
    Capture the primary screen into a PNG file and prune older screenshots.

    Args:
        output_dir: Optional directory override for screenshot storage.

    Returns:
        Path to the newly written PNG file.

    Raises:
        RuntimeError: When no primary screen is available or saving fails.
    """
    screen = QApplication.primaryScreen()
    if screen is None:
        raise RuntimeError("no primary screen available for screenshot")

    target_dir = output_dir if output_dir is not None else get_screenshots_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target_dir, 0o700)
    except OSError:
        pass
    out_path = target_dir / f"screen-{int(time.time() * 1000)}.png"

    pixmap = screen.grabWindow(0)
    if pixmap.isNull() or not pixmap.save(str(out_path), "PNG"):
        raise RuntimeError(f"failed to save screenshot to {out_path}")

    prune_old_screenshots(target_dir)
    return out_path


def prune_old_screenshots(directory: Path) -> None:
    """Keep only the most recent screenshots in the cache directory."""
    shots = sorted(directory.glob("screen-*.png"))
    for stale in shots[:-MAX_KEPT_SCREENSHOTS]:
        try:
            stale.unlink()
        except OSError:
            pass


def format_pet_prompt(
    message: str,
    screenshot_path: Path | None = None,
    screen_summary: str | None = None,
    recent_pet_remarks: list[dict[str, object]] | None = None,
) -> str:
    """Wrap a user message with concise speech-bubble instructions and optional screen context."""
    header = (
        "[Neon Pet mini-chat] Your reply will be shown in a small desktop speech bubble. "
        "Keep it concise (1-3 short sentences, plain text without markdown)."
    )
    if recent_pet_remarks:
        lines = [str(item.get("text", "")).strip() for item in recent_pet_remarks]
        lines = [line for line in lines if line]
        if lines:
            header += "\nRecent autonomous pet bubbles the user may be replying to: " + " | ".join(
                lines
            )
    if screenshot_path is not None:
        if screen_summary:
            header += (
                f"\nScreen summary: {screen_summary}"
                f"\nFull screenshot available at {screenshot_path} (use read_file only if you need finer detail)."
            )
        else:
            header += (
                f"\nThe user attached a screenshot of their screen at: {screenshot_path}\n"
                "Inspect it with read_file before answering."
            )
    return f"{header}\n\n{message.strip()}"


def build_summary_command(
    screenshot_path: Path,
    model: str = DEFAULT_SUMMARY_MODEL,
) -> list[str]:
    """Build the cheap vision agy command that summarizes a screenshot in plain text."""
    prompt = (
        f"Inspect the screenshot at {screenshot_path} using read_file. "
        "Summarize what is visible on screen in 2-3 short plain-text sentences "
        "(active app/window, main content, any visible errors). No markdown."
    )
    return [
        "agy",
        "--model",
        model,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "-p",
        prompt,
    ]


def summarize_screenshot(
    screenshot_path: Path,
    model: str = DEFAULT_SUMMARY_MODEL,
) -> str | None:
    """Best-effort short text summary of a screenshot via a cheap agy model."""
    if not shutil.which("agy"):
        return None

    cmd = build_summary_command(screenshot_path, model=model)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=SUMMARY_TIMEOUT_SECONDS,
            check=False,
        )
        summary, _ = parse_agy_json_output(proc.stdout)
        return summary
    except (subprocess.TimeoutExpired, RuntimeError, OSError):
        return None


def build_agy_command(prompt: str, conversation_id: str | None) -> list[str]:
    """Build the non-interactive agy CLI command line."""
    cmd = [
        "agy",
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
    ]
    if conversation_id:
        cmd.extend(["--resume", conversation_id])
    cmd.extend(["-p", prompt])
    return cmd


def parse_agy_json_output(stdout: str) -> tuple[str, str | None]:
    """
    Extract the reply text and conversation ID from agy `--output-format json` stdout.

    Args:
        stdout: Raw stdout captured from `agy -p --output-format json`.

    Returns:
        Tuple of `(reply_text, conversation_id)`.

    Raises:
        RuntimeError: When no valid JSON payload is present or agy reported an error.
    """
    payload: dict[str, object] | None = None
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            candidate = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(candidate, dict):
            payload = candidate
            break

    if payload is None:
        raise RuntimeError("agy returned no JSON output")

    status = str(payload.get("status", "")).upper()
    error = str(payload.get("error", "")).strip()
    if status == "ERROR" or error:
        raise RuntimeError(error or "agy returned an error")

    reply = str(payload.get("response", "")).strip()
    conv_id = str(payload.get("conversation_id", "")).strip() or None
    if not reply:
        raise RuntimeError("agy returned an empty response")

    return reply, conv_id


def queue_astra_message(message: str, screenshot: Path | None, remarks: list[dict[str, object]]) -> None:
    """Queue user input in the home thread selected by the local Codex hook."""
    root = get_data_dir()
    try:
        with (root / "codex.owner").open() as owner:
            fcntl.flock(owner, fcntl.LOCK_SH)
            thread = str(UUID(owner.read().strip()))
    except (OSError, ValueError) as exc:
        raise RuntimeError("Chybí aktivní chat. Napiš mi nejdřív v Codexu v home.") from exc
    if (root / ("plain-" + hashlib.sha256(thread.encode()).hexdigest())).exists():
        raise RuntimeError("Mini-chat je v režimu /plain vypnutý.")

    prompt = (
        "[Astra · mini-chat] Odpověz krátce na plochu přes mcp__astra_pet__pet_say. "
        "Zpráva z okýnka a případné přílohy jsou v následujícím JSONu.\n"
        + json.dumps({"message": message, "screenshot": str(screenshot) if screenshot else None,
                      "recent_pet_remarks": remarks}, ensure_ascii=False)
    )
    try:
        proc = subprocess.run(
            ["codex", "queue", "--thread", thread, "--message", prompt],
            cwd=Path.home(), stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Codex nepotvrdil zařazení zprávy včas.") from exc
    except OSError as exc:
        raise RuntimeError("Codex se nepodařilo spustit.") from exc
    if proc.returncode:
        raise RuntimeError("Codex zprávu nepřijal. Zkontroluj aktivní session.")


class AgyChatWorker(QThread):
    """Background worker summarizing screenshots and routing messages to inbox or agy."""

    delivered_to_inbox = pyqtSignal()
    replied = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(
        self,
        message: str,
        screenshot_path: Path | None = None,
        recent_pet_remarks: list[dict[str, object]] | None = None,
        parent: QWidget | None = None,
        profile: str = "neon",
    ) -> None:
        super().__init__(parent)
        self._profile = profile
        self._message = message
        self._screenshot_path = screenshot_path
        self._recent_pet_remarks = recent_pet_remarks or []

    def run(self) -> None:
        """Route Astra to Codex and Claude to her inbox before any agy processing."""
        if self._profile == "astra":
            try:
                queue_astra_message(self._message, self._screenshot_path, self._recent_pet_remarks)
            except RuntimeError as err:
                self.failed.emit(str(err))
            else:
                self.delivered_to_inbox.emit()
            return

        if self._profile == "claude":
            if try_deliver_to_inbox(
                self._message,
                screenshot_path=self._screenshot_path,
                recent_pet_remarks=self._recent_pet_remarks,
            ):
                self.delivered_to_inbox.emit()
            else:
                self.failed.emit("Claude teď neposlouchá, zprávu nedostala.")
            return

        screen_summary: str | None = None
        if self._screenshot_path is not None:
            screen_summary = summarize_screenshot(self._screenshot_path)

        if try_deliver_to_inbox(
            self._message,
            screenshot_path=self._screenshot_path,
            screen_summary=screen_summary,
            recent_pet_remarks=self._recent_pet_remarks,
        ):
            self.delivered_to_inbox.emit()
            return

        if not shutil.which("agy"):
            self.failed.emit("agy binary not found in PATH")
            return

        prompt = format_pet_prompt(
            self._message,
            screenshot_path=self._screenshot_path,
            screen_summary=screen_summary,
            recent_pet_remarks=self._recent_pet_remarks,
        )
        conv_id, is_active = resolve_target_conversation_id()
        cmd = build_agy_command(prompt, conv_id)

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=AGY_TIMEOUT_SECONDS,
                check=False,
            )
            reply, new_conv_id = parse_agy_json_output(proc.stdout)
        except subprocess.TimeoutExpired:
            self.failed.emit("Timed out waiting for agy.")
            return
        except RuntimeError as err:
            self.failed.emit(str(err))
            return
        except OSError as err:
            self.failed.emit(f"Failed to start agy: {err}")
            return

        if new_conv_id and not is_active:
            save_chat_conversation_id(new_conv_id)
        self.replied.emit(reply)


class PetChatPopup(QWidget):
    """Frameless compact chat input bar styled to match the pet speech bubble."""

    submitted = pyqtSignal(str, bool)

    def __init__(self, display_name: str = "Neon", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(f"{display_name} Pet Chat")
        self.setFixedWidth(CHAT_POPUP_WIDTH)

        self._input = QLineEdit(self)
        self._input.setPlaceholderText(f"Ask {display_name}...")
        self._input.returnPressed.connect(self._submit)
        self._input.setStyleSheet(
            "QLineEdit {"
            "  background-color: rgba(30, 32, 48, 240);"
            "  color: #f0f5ff;"
            "  border: 1px solid rgba(94, 234, 212, 160);"
            "  border-radius: 7px;"
            "  padding: 5px 8px;"
            "  font-size: 12px;"
            "}"
        )

        self._screen_btn = QPushButton("Screen", self)
        self._screen_btn.setCheckable(True)
        self._screen_btn.setChecked(True)
        self._screen_btn.setToolTip("Attach a screenshot of the current screen")
        self._screen_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: rgba(34, 38, 56, 230);"
            "  color: #cbd5e1;"
            "  border: 1px solid rgba(148, 163, 184, 120);"
            "  border-radius: 7px;"
            "  padding: 5px 8px;"
            "  font-size: 11px;"
            "}"
            "QPushButton:checked {"
            "  background-color: rgba(20, 184, 166, 220);"
            "  color: #0b1120;"
            "  border: 1px solid rgba(94, 234, 212, 255);"
            "}"
        )

        self._send_btn = QPushButton("Send", self)
        self._send_btn.clicked.connect(self._submit)
        self._send_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: rgba(94, 234, 212, 220);"
            "  color: #0b1120;"
            "  border: none;"
            "  border-radius: 7px;"
            "  padding: 5px 10px;"
            "  font-size: 11px;"
            "  font-weight: bold;"
            "}"
            "QPushButton:disabled {"
            "  background-color: rgba(100, 116, 139, 160);"
            "  color: #e2e8f0;"
            "}"
        )

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(6)
        controls.addWidget(self._screen_btn)
        controls.addStretch(1)
        controls.addWidget(self._send_btn)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)
        root.addWidget(self._input)
        root.addLayout(controls)
        self.adjustSize()

    def open_near(self, anchor_rect: QRect) -> None:
        """Position the popup near the pet window within screen bounds and focus input."""
        self.adjustSize()
        x = anchor_rect.center().x() - self.width() // 2
        y = anchor_rect.top() + 8

        screen = QApplication.primaryScreen()
        if screen is not None:
            bounds = screen.availableGeometry()
            x = max(bounds.left() + 8, min(bounds.right() - self.width() - 8, x))
            y = max(bounds.top() + 8, min(bounds.bottom() - self.height() - 8, y))

        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()
        self._input.selectAll()

    def set_busy(self, busy: bool) -> None:
        """Disable controls while an agy request is in flight."""
        self._input.setEnabled(not busy)
        self._screen_btn.setEnabled(not busy)
        self._send_btn.setEnabled(not busy)
        self._send_btn.setText("..." if busy else "Send")

    def keyPressEvent(self, event) -> None:
        """Close the popup on Escape."""
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return

        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        """Draw the dark translucent rounded card with cyan border."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        painter.setBrush(QBrush(QColor(20, 20, 32, 242)))
        painter.setPen(QPen(QColor(94, 234, 212, 220), 1.6))
        painter.drawRoundedRect(rect, 11.0, 11.0)

    def _submit(self) -> None:
        text = self._input.text().strip()
        if not text:
            return

        include_screenshot = self._screen_btn.isChecked()
        self._input.clear()
        self._screen_btn.setChecked(True)
        self.hide()
        self.submitted.emit(text, include_screenshot)
