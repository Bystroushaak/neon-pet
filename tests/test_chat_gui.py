"""Offscreen desktop client tests using isolated journals and inboxes."""

import json
import os
import socket
import tempfile
import uuid
from pathlib import Path

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from neon_pet.bus import append_bus_message

pytest.importorskip("ai_chat.store", reason="optional ai-chat backend")
from neon_pet.chat_gui import MONITOR, ROLE, Chat


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, monkeypatch):
    # Short paths keep AF_UNIX sockets under the Linux length limit.
    with tempfile.TemporaryDirectory() as d:
        monkeypatch.setenv("AI_CHAT_DIR", d)
        monkeypatch.setenv("NEON_PET_DATA_DIR", d)
        monkeypatch.setattr("getpass.getuser", lambda: "tester")
        errors = []
        monkeypatch.setattr(
            QMessageBox, "warning", lambda *args: errors.append(args[1:])
        )
        w = Chat()
        w.show()
        app.processEvents()
        try:
            yield w, errors, Path(d)
        finally:
            w.timer.stop()
            w.close()


@pytest.fixture
def controls(window):
    w, errors, _ = window

    def finish():
        for i in range(500):
            QTest.qWait(10)
            if not w.pending:
                break
        assert not errors and not w.pending, errors

    def select(k):
        item = next(
            w.nav.item(i) for i in range(w.nav.count()) if w.nav.item(i).data(ROLE) == k
        )
        QTest.mouseClick(
            w.nav.viewport(),
            Qt.MouseButton.LeftButton,
            pos=w.nav.visualItemRect(item).center(),
        )
        assert w.current == k, w.current

    return finish, select


def test_rooms_dm_and_monitor(window, controls):
    w, _, _ = window
    finish, select = controls
    w.membership.click()
    finish()
    assert "#general" in w.joined
    w.editor.setPlainText("-- ahoj 🏓\n<čau>")
    QTest.keyClick(w.editor, Qt.Key.Key_Return)
    finish()
    assert "<čau>" in w.history.toPlainText()
    w.store.append("alice", "dm", "bob", "test monitor")
    w.store.append("alice", "dm", w.actor, "test inbox")
    QTest.qWait(650)
    assert "@alice" in w.messages
    w.editor.setPlainText("draft")
    select("@alice")
    assert (
        "test inbox" in w.history.toPlainText()
        and "test monitor" not in w.history.toPlainText()
    )
    w.editor.setPlainText("Ahoj!")
    w.submit.click()
    finish()
    assert w.store.dm_history(w.actor, "alice")[-1].text == "Ahoj!"
    select(MONITOR)
    assert w.compose.isHidden() and "test monitor" in w.history.toPlainText()
    select("#general")
    assert w.editor.toPlainText() == "draft"
    w.membership.click()
    finish()
    assert not w.joined and len(w.store.unread_for("bob")) == 1


def test_pet_views_and_delivery(window, controls, monkeypatch):
    w, errors, root = window
    finish, select = controls
    monkeypatch.setenv("PATH", str(root))
    select("pet:all")

    def send(text):
        w.editor.setPlainText(text)
        w.submit.click()
        finish()
        assert text in w.history.toPlainText()

    send("Ahoj všem")
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(root / "chat_inbox.sock"))
    server.listen()
    server.settimeout(1)
    for profile in ("neon", "claude"):
        select("pet:" + profile)
        assert not w.membership.isVisible()
        send("Zkouška " + profile)
        with server.accept()[0] as c:
            data = json.loads(c.recv(8192))
            assert (
                data["message"] == "Zkouška " + profile and data["screenshot"] is None
            )
    server.close()
    thread = str(uuid.uuid4())
    (root / "codex.owner").write_text(thread)
    fake = root / "codex"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$NEON_PET_DATA_DIR/queued"\n')
    fake.chmod(0o700)
    select("pet:astra")
    send("Astra 🏓")
    assert (
        thread in (root / "queued").read_text()
        and "Astra 🏓" in (root / "queued").read_text()
    )
    append_bus_message("astra", "Odpověď")
    QTest.qWait(600)
    assert "Odpověď" in w.history.toPlainText()
    assert "Zkouška neon" not in w.history.toPlainText()
    select("pet:all")
    assert "Zkouška neon" in w.history.toPlainText()
    w.store.append("claude", "dm", w.actor, "ai-chat only")
    QTest.qWait(600)
    select("@claude")
    assert "Zkouška claude" not in w.history.toPlainText()
    select("pet:claude")
    assert "ai-chat only" not in w.history.toPlainText()
    w.editor.setPlainText("offline")
    w.submit.click()
    for _ in range(500):
        if errors:
            break
        QTest.qWait(10)
    assert (
        errors
        and "neposlouchá" in errors[-1][-1]
        and w.editor.toPlainText() == "offline"
    ), errors
    assert "offline" not in w.history.toPlainText()


def test_tab_completion(window, app):
    w, _, _ = window
    for name in ("claude", "codex", "agy", "test-1"):
        w.store.append(name, "chat", "#general", "hi")
    w.refresh()
    w.show()
    e = w.editor
    e.setFocus()
    app.processEvents()

    def fill(t):
        e.setPlainText(t)
        e.moveCursor(QTextCursor.MoveOperation.End)

    def tab(expected, reverse=False):
        QTest.keyClick(
            e,
            Qt.Key.Key_Tab,
            Qt.KeyboardModifier.ShiftModifier
            if reverse
            else Qt.KeyboardModifier.NoModifier,
        )
        assert e.toPlainText() == expected, (repr(e.toPlainText()), repr(expected))

    fill("")
    tab("@agy ")
    tab("@claude ")
    tab("@agy ", True)
    fill("as")
    tab("@codex ")
    fill("čau @Neon")
    tab("čau @agy ")
    fill("viz #ge")
    tab("viz #general ")
    fill("c")
    tab("@claude ")
    tab("@codex ")
    tab("@claude ", True)
    fill("čau 🏓 @CO")
    tab("čau 🏓 @codex ")
    fill("první\ntest-")
    tab("první\n@test-1 ")
    fill("co, ahoj")
    e.moveCursor(QTextCursor.MoveOperation.Start)
    for _ in range(2):
        e.moveCursor(QTextCursor.MoveOperation.Right)
    tab("@codex, ahoj")
    fill("@")
    tab("@agy ")
    QTest.keyClicks(e, "co")
    tab("@agy @codex ")
    w.open_chat("@claude")
    fill("@astra")
    tab("@codex ")
    w.open_chat("pet:all")
    fill("a")
    tab("@astra ")
    fill("@ne")
    tab("@neon ")
    w.open_chat("#general")
    tab("@agy @codex " + "\t")
    assert len(w.store.read_snapshot().events) == 4


@pytest.mark.parametrize("target", ["#general", "@alice", "pet:all"])
def test_scroll_to_bottom_only_after_own_send(window, controls, target):
    w, _, _ = window
    finish, _ = controls

    def incoming(text):
        if target == "pet:all":
            append_bus_message("neon", text)
        elif target == "@alice":
            w.store.append("alice", "dm", w.actor, text)
        else:
            w.store.append("alice", "chat", target, text)
        w.refresh()

    incoming("history\n" * 100)
    w.open_chat(target)
    bar = w.history.verticalScrollBar()
    assert bar.maximum() > 100
    bar.setValue(50)
    incoming("incoming")
    assert bar.value() == 50
    w.editor.setPlainText("outgoing")
    w.submit.click()
    finish()
    assert "outgoing" in w.history.toPlainText()
    assert bar.value() == bar.maximum()


def test_send_does_not_scroll_another_room(window, controls):
    w, _, _ = window
    finish, _ = controls
    w.store.append("alice", "chat", "#other", "history\n" * 100)
    w.refresh()
    w.editor.setPlainText("outgoing")
    w.send()
    w.open_chat("#other")
    bar = w.history.verticalScrollBar()
    bar.setValue(50)
    finish()
    assert bar.value() == 50


def test_pet_badges_follow_visible_messages_in_active_window(window):
    w, _, _ = window
    w.open_chat("pet:all")
    other = QMessageBox()
    other.show()
    other.activateWindow()
    QTest.qWait(40)
    assert not w.isActiveWindow()

    append_bus_message("astra", "starší 🏓", now_ms=1000)
    append_bus_message("user", "řádek\n" * 100, kind="post", now_ms=1001)
    append_bus_message("astra", "novější", now_ms=1002)
    w.refresh()
    QTest.qWait(40)

    def check(count):
        suffix = f"   • {count}" if count else ""
        assert w.items["pet:astra"].text() == "@astra" + suffix
        assert w.items["pet:all"].text() == "#pet-bus" + suffix

    check(2)
    other.close()
    w.activateWindow()
    QTest.qWait(40)
    assert w.isActiveWindow()
    check(1)
    assert {m.text for m in w.pet_unread} == {"starší 🏓"}
    bar = w.history.verticalScrollBar()
    bar.setValue(0)
    QTest.qWait(40)
    check(0)
    append_bus_message("astra", "mimo obrazovku", now_ms=1003)
    w.refresh()
    QTest.qWait(40)
    check(1)
    w.open_chat("pet:astra")
    QTest.qWait(40)
    check(0)


def test_pet_badges_independent_of_timestamp_and_dm(window):
    w, _, _ = window
    w.activateWindow()
    w.store.append("claude", "dm", w.actor, "initial")
    w.refresh()
    w.store.append("claude", "dm", w.actor, "new DM")
    append_bus_message("claude", "první", now_ms=1234)
    append_bus_message("neon", "druhá", now_ms=1234)
    w.refresh()
    w.open_chat("pet:claude")
    QTest.qWait(40)
    assert w.items["pet:all"].text().endswith("• 1")
    assert w.items["pet:neon"].text().endswith("• 1")
    assert w.items["pet:claude"].text() == "@claude"
    assert w.items["@claude"].text().endswith("• 1")
    w.open_chat("pet:all")
    QTest.qWait(40)
    assert w.items["pet:neon"].text() == "@neon"
    assert w.items["@claude"].text().endswith("• 1")
