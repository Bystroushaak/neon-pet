"""Local desktop client for ai-chat."""

import getpass
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QEvent, QProcess, QProcessEnvironment, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

import neon_pet
from neon_pet.paths import get_bus_path
from neon_pet.pet_client import BUS, PETS, views

try:
    import ai_chat
    from ai_chat.store import (
        JournalStore,
        file_signature,
        normalize_room,
        resolve_data_dir,
        validate_actor,
    )
except ModuleNotFoundError as exc:
    if exc.name != "ai_chat":
        raise
    raise SystemExit(
        "AI Chat requires the ai-chat backend. Install its checkout in this Python environment or add its src directory to PYTHONPATH."
    ) from exc

MONITOR = "Provoz · všechny zprávy"
ROLE = Qt.ItemDataRole.UserRole
PET_ALIASES = {"astra": "@codex", "neon": "@agy"}


class Editor(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.completion = None
        self.cursorPositionChanged.connect(self.reset_completion)
        self.textChanged.connect(self.reset_completion)
        self.selectionChanged.connect(self.reset_completion)

    def reset_completion(self):
        self.completion = None

    def complete_nick(self, step):
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        if self.completion:
            start, matches, index, space = self.completion
            index = (index + step) % len(matches)
        else:
            chat = self.window()
            cursor.movePosition(
                QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
            before = cursor.selectedText()
            match = re.search(r"(?<![\w.@#-])([@#][\w.-]*|[\w][\w.-]*)$", before)
            if not match and cursor.block().text():
                return False
            token = match[1] if match else ""
            channel = token.startswith("#")
            marker = "#" if channel else "@"
            prefix = token.lstrip("@#").casefold()
            pet = chat.current in PETS
            pool = PETS.values() if pet else chat.messages
            matches = sorted(
                (
                    k
                    for k in pool
                    if k.startswith(marker) and k[1:].casefold().startswith(prefix)
                ),
                key=str.casefold,
            )
            # Pet names are search aliases. Only insert routable ai-chat nicks.
            if not pet and not channel and prefix:
                for alias, nick in PET_ALIASES.items():
                    if (
                        alias.startswith(prefix)
                        and nick in pool
                        and nick not in matches
                    ):
                        matches.append(nick)
            if not matches:
                return False
            cursor = self.textCursor()
            # Nicknames are ASCII. Qt offsets count UTF-16 units before the nick.
            start = cursor.position() - len(token)
            index = 0 if step > 0 else -1
            space = " " if cursor.atBlockEnd() else ""
        cursor.setPosition(start, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(matches[index] + space)
        self.setTextCursor(cursor)
        self.completion = start, matches, index, space
        return True

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Shift:
            return super().keyPressEvent(event)
        if event.key() in (
            Qt.Key.Key_Tab,
            Qt.Key.Key_Backtab,
        ) and event.modifiers() in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.ShiftModifier,
        ):
            backwards = (
                event.key() == Qt.Key.Key_Backtab
                or event.modifiers() == Qt.KeyboardModifier.ShiftModifier
            )
            if self.complete_nick(-1 if backwards else 1):
                event.accept()
                return
        self.reset_completion()
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.window().send()
        else:
            super().keyPressEvent(event)


class Chat(QWidget):
    def __init__(self):
        super().__init__()
        self.actor = validate_actor(getpass.getuser())
        self.store = JournalStore(resolve_data_dir())
        self.current = "#general"
        self.extra = set()
        self.drafts = {}
        self.seen = {}
        self.pet_unread = set()
        self.pet_ranges = []
        self.signature = self.pending = None
        self.displayed = None
        self.messages = {"#general": [], MONITOR: []}
        self.joined = set()
        self.setWindowTitle("AI Chat")
        self.resize(960, 660)
        self.setMinimumSize(650, 400)
        self.setStyleSheet("""
            QWidget {background:#151923;color:#e3e8f3;font-size:11pt;font-family:'DejaVu Sans','Noto Color Emoji'}
            QLabel#title {font-size:16pt;font-weight:bold}
            QLabel#note {color:#a6b1c9;font-size:10pt}
            QListWidget,QTextBrowser,QPlainTextEdit {background:#1e2431;border:1px solid #30394c;
              border-radius:8px;padding:8px;selection-background-color:#355583}
            QListWidget::item {padding:8px;border-radius:5px}
            QListWidget::item:selected {background:#344967;color:white}
            QPushButton {border:none;border-radius:6px;padding:9px;background:#334059}
            QPushButton:hover {background:#465878}
            QPushButton#send {background:#72dfc4;color:#101927;font-weight:bold}
            QPushButton:disabled {color:#788399;background:#262d3c}
        """)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        left, right = QVBoxLayout(), QVBoxLayout()
        layout.addLayout(left)
        layout.addLayout(right, 1)
        self.nav = QListWidget()
        self.nav.setFixedWidth(224)
        self.nav.currentItemChanged.connect(self.select)
        left.addWidget(QLabel("AI Chat   ·   " + self.actor))
        left.addWidget(self.nav)
        add = QPushButton("+  Kanál nebo DM")
        add.clicked.connect(self.create)
        left.addWidget(add)
        header = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("title")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        self.membership = QPushButton()
        self.membership.clicked.connect(self.toggle)
        header.addWidget(self.title, 1)
        header.addWidget(self.membership)
        right.addLayout(header)
        self.history = QTextBrowser()
        self.history.setOpenLinks(False)
        # Wait until Qt has finished layout and restored the scroll position.
        self.read_timer = QTimer(self)
        self.read_timer.setSingleShot(True)
        self.read_timer.timeout.connect(self.mark_visible_pets)
        self.history.verticalScrollBar().valueChanged.connect(self.schedule_read)
        self.history.viewport().installEventFilter(self)
        self.installEventFilter(self)
        right.addWidget(self.history, 1)
        self.compose = QWidget()
        row = QHBoxLayout(self.compose)
        row.setContentsMargins(0, 0, 0, 0)
        self.editor = Editor()
        self.editor.setFixedHeight(82)
        self.submit = QPushButton("Odeslat")
        self.submit.setObjectName("send")
        self.submit.clicked.connect(self.send)
        row.addWidget(self.editor)
        row.addWidget(self.submit)
        right.addWidget(self.compose)
        self.note = QLabel()
        self.note.setObjectName("note")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        right.addWidget(self.note)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.hide()
        right.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.refresh()

    def refresh(self):
        try:
            sig = (
                file_signature(self.store.journal_path),
                file_signature(get_bus_path()),
            )
            if sig == self.signature:
                return
            snap = self.store.read_snapshot()
            pet_views = views()
        except (ValueError, OSError, KeyError) as err:
            self.status.setText(str(err))
            self.status.show()
            return
        self.signature = sig
        if not self.pending:
            self.status.hide()
        me = snap.agents.get(self.actor)
        self.joined = me.joined if me else set()
        # Start with a clean slate and discard entries rotated out of the bus.
        if BUS in self.messages:
            current = set(pet_views[BUS])
            self.pet_unread.intersection_update(current)
            self.pet_unread.update(
                m for m in current.difference(self.messages[BUS]) if m.actor != "user"
            )
        self.messages = {
            key: [] for key in snap.rooms | self.extra | {MONITOR, self.current}
        }
        for name in snap.agents:
            if name != self.actor:
                self.messages.setdefault("@" + name, [])
        for e in snap.events:
            if e.action not in ("chat", "dm"):
                continue
            self.messages[MONITOR].append(e)
            if e.action == "chat":
                self.messages[e.target].append(e)
            elif self.actor in (e.actor, e.target):
                peer = e.target if e.actor == self.actor else e.actor
                self.messages.setdefault("@" + peer, []).append(e)
        self.messages.update(pet_views)
        self.render(False)

    def eventFilter(self, watched, event):
        if event.type() in (
            QEvent.Type.WindowActivate,
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self.schedule_read()
        return super().eventFilter(watched, event)

    def schedule_read(self):
        if self.current in PETS:
            self.read_timer.start(0)

    def mark_visible_pets(self):
        if (
            self.current not in PETS
            or not self.pet_unread
            or not self.isActiveWindow()
            or self.isMinimized()
            or not self.history.isVisible()
        ):
            return
        cursor = self.history.textCursor()
        height = self.history.viewport().height()
        before = len(self.pet_unread)
        for msg, start, end in self.pet_ranges:
            if msg not in self.pet_unread:
                continue
            cursor.setPosition(start)
            if self.history.cursorRect(cursor).top() >= height:
                break
            cursor.setPosition(end)
            if self.history.cursorRect(cursor).bottom() >= 0:
                self.pet_unread.remove(msg)
        if len(self.pet_unread) != before:
            for key in PETS:
                self.update_badge(key)

    def update_badge(self, key):
        history = self.messages[key]
        if key in PETS:
            diff = sum(m in self.pet_unread for m in history)
        else:
            diff = len(history) - self.seen.setdefault(key, len(history))
        self.items[key].setText(
            PETS.get(key, key) + (f"   • {diff}" if diff > 0 else "")
        )

    def render(self, switched):
        key = self.current
        events = self.messages[key]
        if key not in PETS:
            self.seen[key] = len(events)
        self.nav.blockSignals(True)
        keys_now = frozenset(self.messages)
        rebuild = getattr(self, "nav_keys", None) != keys_now
        if rebuild:
            self.nav.clear()
            self.nav_keys = keys_now
            self.items = {}
        for label, keys in [
            ("KANÁLY", sorted(k for k in self.messages if k.startswith(("#", "/")))),
            ("PŘÍMÉ ZPRÁVY", sorted(k for k in self.messages if k.startswith("@"))),
            ("PET CHAT", list(PETS)),
            ("PŘEHLED", [MONITOR]),
        ]:
            if rebuild:
                section = QListWidgetItem(label, self.nav)
                section.setFlags(Qt.ItemFlag.NoItemFlags)
                section.setForeground(QColor("#93a5c3"))
            for k in keys:
                if rebuild:
                    self.items[k] = QListWidgetItem(self.nav)
                item = self.items[k]
                self.update_badge(k)
                item.setData(ROLE, k)
                item.setToolTip(PETS.get(k, k))
                if k == key:
                    self.nav.setCurrentItem(item)
        self.nav.blockSignals(False)
        monitor = key == MONITOR
        dm = key.startswith("@")
        pet = key in PETS
        label = PETS.get(key, key)
        self.title.setText("Pet chat  ·  " + label if pet else label)
        self.membership.setVisible(not (dm or monitor or pet))
        self.membership.setText("Opustit" if key in self.joined else "Připojit")
        self.compose.setVisible(not monitor)
        self.editor.setPlaceholderText("Zpráva pro " + label)
        self.note.setText(
            "Jen pro čtení · včetně DM mezi agenty"
            if monitor
            else "Enter odešle   ·   Shift+Enter vloží řádek"
            + ("" if dm else "   ·   @jméno upozorní agenta")
        )
        if pet:
            self.note.setText(
                "Společný pet bus · zprávu uvidí všichni peti"
                if key == BUS
                else "Mini-chat bez screenshotu · zprávy i bubliny jsou na společném pet busu"
            )
        if not monitor:
            self.note.setText(self.note.text() + "   ·   Tab doplní nick nebo #kanál")
        version = (key, len(events), events[-1] if events else None)
        if version == self.displayed:
            return
        self.displayed = version
        bar = self.history.verticalScrollBar()
        pos = bar.value()
        bottom = switched or pos >= bar.maximum() - 5
        self.pet_ranges.clear()
        self.history.clear()
        cursor = self.history.textCursor()

        def write(text, color, bold=False):
            fmt = cursor.charFormat()
            fmt.setForeground(QColor(color))
            fmt.setFontWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
            cursor.insertText(text, fmt)

        day = None
        for e in events:
            at = datetime.fromisoformat(e.at).astimezone()
            if day != at.date():
                day = at.date()
                write(at.strftime("%d. %m. %Y") + "\n\n", "#9eabc3")
            write(at.strftime("%H:%M:%S") + "   ", "#9eabc3")
            write(
                e.actor,
                "#72dfc4" if e.actor == ("user" if pet else self.actor) else "#9cbfff",
                True,
            )
            if monitor or key == BUS or (pet and e.target not in ("all", key[4:])):
                write("  →  " + ("@" if e.action == "dm" else "") + e.target, "#c6a9fa")
            start = cursor.position() + 1
            write("\n" + e.text + "\n\n", "#e5e9f2")
            if pet:
                self.pet_ranges.append((e, start, cursor.position() - 2))
        if not events:
            write("Zatím žádné zprávy.", "#9eabc3")
        bar.setValue(bar.maximum() if bottom else pos)
        self.schedule_read()

    def select(self, item, previous):
        if item and item.data(ROLE):
            self.open_chat(item.data(ROLE))

    def open_chat(self, key):
        self.drafts[self.current] = self.editor.toPlainText()
        self.editor.reset_completion()
        self.current = key
        self.editor.setPlainText(self.drafts.get(key, ""))
        self.editor.moveCursor(QTextCursor.MoveOperation.End)
        self.render(True)
        self.editor.setFocus()

    def create(self):
        value, ok = QInputDialog.getText(
            self, "Otevřít", "Kanál #název, cesta nebo @kontakt"
        )
        if not ok:
            return
        value = value.strip()
        try:
            key = (
                "@" + validate_actor(value[1:])
                if value.startswith("@")
                else normalize_room(value)
            )
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Neplatný název", str(exc))
            return
        self.extra.add(key)
        self.messages.setdefault(key, [])
        self.open_chat(key)

    def toggle(self):
        self.run(["leave" if self.current in self.joined else "join", self.current])

    def send(self):
        key = self.current
        text = self.editor.toPlainText()
        if not text.strip() or key == MONITOR or self.pending:
            return
        if key in PETS:
            self.run([key], text)
            return
        args = ["dm", key[1:]] if key.startswith("@") else ["say", "--channel", key]
        self.run(args + ["--", text], text)

    def run(self, args, text=None):
        if self.pending:
            return
        key = self.current
        proc = QProcess(self)
        # A checkout launcher may have added both packages to sys.path.
        # Give the child processes the same imports when started from a desktop menu.
        env = QProcessEnvironment.systemEnvironment()
        roots = [
            str(Path(pkg.__file__).resolve().parents[1]) for pkg in (neon_pet, ai_chat)
        ]
        if env.value("PYTHONPATH"):
            roots.append(env.value("PYTHONPATH"))
        env.insert("PYTHONPATH", os.pathsep.join(roots))
        proc.setProcessEnvironment(env)
        self.pending = proc
        self.submit.setEnabled(False)
        self.membership.setEnabled(False)
        self.status.setText("Odesílám do " + PETS.get(key, key) + "…")
        self.status.show()

        def done(code):
            if self.pending is not proc:
                return
            self.pending = None
            self.submit.setEnabled(True)
            self.membership.setEnabled(True)
            error = bytes(proc.readAllStandardError()).decode(errors="replace").strip()
            proc.deleteLater()
            if not code and text is not None:
                if key == self.current and text == self.editor.toPlainText():
                    self.editor.clear()
                if self.drafts.get(key) == text:
                    self.drafts.pop(key)
            self.signature = None
            self.refresh()
            if not code and text is not None and key == self.current:
                bar = self.history.verticalScrollBar()
                bar.setValue(bar.maximum())
            if code or error:
                QMessageBox.warning(
                    self,
                    "Chyba" if code else "Zpráva uložena · upozornění",
                    error or proc.errorString(),
                )

        proc.finished.connect(
            lambda code, status: done(
                code if status == QProcess.ExitStatus.NormalExit else 1
            )
        )
        proc.errorOccurred.connect(
            lambda err: done(1) if err == QProcess.ProcessError.FailedToStart else None
        )
        if key in PETS:
            proc.start(sys.executable, ["-P", "-m", "neon_pet.pet_client", *args])
            proc.write(text.encode())
            proc.closeWriteChannel()
            return
        proc.start(
            sys.executable,
            [
                "-P",
                "-m",
                "ai_chat.cli",
                "--dir",
                str(self.store.data_dir),
                "--actor",
                self.actor,
                *args,
            ],
        )

    def closeEvent(self, event):
        if self.pending:
            event.ignore()
            self.status.setText("Čekám na dokončení odesílání…")
            self.status.show()


def main() -> int:
    app = QApplication(sys.argv)
    window = Chat()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
