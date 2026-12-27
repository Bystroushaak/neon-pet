from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import socket
import time

import importlib.util

spec = importlib.util.spec_from_file_location(
    "astra", Path(__file__).resolve().parents[1] / "examples/codex/astra.py"
)
astra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(astra)
handle = astra.handle


def test_bridge(tmp_path):
    def event(name, session="a", **kw):
        return handle(
            dict(hook_event_name=name, session_id=session, cwd=str(Path.home()), **kw),
            tmp_path,
        )

    log = tmp_path / "interactions.jsonl"
    click = json.dumps(dict(at=int(time.time() * 1000), type="headpat")) + "\n"
    log.write_text(click + click)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(tmp_path / "pet.sock"))
        server.listen()
        server.settimeout(1)
        for name, pose in [
            ("UserPromptSubmit", "thinking"),
            ("PreToolUse", "working"),
            ("PostToolUse", "thinking"),
            ("Stop", "idle"),
            ("Interrupt", "idle"),
        ]:
            result = event(name)
            with server.accept()[0] as client:
                assert json.loads(client.recv(1024))["pose"] == pose
            if name == "UserPromptSubmit":
                assert "2× headpat" in result["hookSpecificOutput"]["additionalContext"]
            else:
                assert not result
    with log.open("a") as out:
        out.write(click)
    assert not event("PostToolUse", session="other")
    assert not event("PostToolUse", tool_name="mcp__astra_pet__pet_say")
    assert not event("UserPromptSubmit", prompt="/plain")
    assert not event("UserPromptSubmit", prompt="abc")
    assert event("UserPromptSubmit", prompt="/plain off")
    with log.open("a") as out:
        out.write(click)
    with ThreadPoolExecutor(5) as pool:
        assert sum(bool(r) for r in pool.map(event, ["PostToolUse"] * 5)) == 1


def test_bus(tmp_path):
    root = tmp_path / "profiles/astra"
    root.mkdir(parents=True)
    bus = tmp_path / "bus.jsonl"
    data = dict(
        hook_event_name="UserPromptSubmit", cwd=str(Path.home()), session_id="test"
    )
    now = int(time.time() * 1000)

    def line(text, sender="neon", target="all", at=now):
        return json.dumps({"text": text, "from": sender, "to": target, "at": at}) + "\n"

    bus.write_text(
        line("own", "astra")
        + line("private", target="claude")
        + line("duplicate", "user")
        + line("old", at=now - 910000)
        + line("first")
    )
    assert not handle(dict(data, prompt="/plain"), root)
    result = handle(dict(data, prompt="/plain off"), root)["hookSpecificOutput"][
        "additionalContext"
    ]
    assert "first" in result and not any(
        x in result for x in ("own", "private", "duplicate", "old")
    )
    post = dict(data, hook_event_name="PostToolUse")
    assert not handle(post, root)
    bus.write_text(
        line("first") + line("second", "claude", "astra") + line("third").rstrip()
    )
    with ThreadPoolExecutor(5) as pool:
        results = [r for r in pool.map(lambda _: handle(post, root), range(5)) if r]
    assert len(results) == 1 and "second" in str(results)
    assert "first" not in str(results) and "third" not in str(results)
    with bus.open("a") as out:
        out.write("\n")
    assert "third" in str(handle(post, root))
    assert not handle(post, root)


def test_listener(tmp_path, monkeypatch):
    from uuid import uuid4
    import pytest
    import subprocess

    root = tmp_path / "profiles/astra"
    root.mkdir(parents=True)
    bus = tmp_path / "bus.jsonl"
    session = str(uuid4())

    def event(name, prompt="", sid=session):
        return handle(
            dict(
                hook_event_name=name,
                cwd=str(Path.home()),
                session_id=sid,
                prompt=prompt,
            ),
            root,
        )

    now = int(time.time() * 1000)

    def speak(text):
        with bus.open("a") as out:
            print(
                json.dumps({"at": now, "from": "claude", "to": "all", "text": text}),
                file=out,
            )

    queued = []

    def queue(args, **kw):
        queued.append(args)
        if len(queued) == 1:
            raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(astra.subprocess, "run", queue)
    event("UserPromptSubmit")
    speak("secret text")
    astra.wake_if_idle(root, now)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(root / "pet.sock"))
        server.listen(32)
        astra.wake_if_idle(root, now)
        assert not queued
        event("Stop")
        with pytest.raises(subprocess.CalledProcessError):
            astra.wake_if_idle(root, now)
        astra.wake_if_idle(root, now + 100)
        astra.wake_if_idle(root, now + 40000)
        assert len(queued) == 2
        assert queued[-1][1:] == ["queue", "--thread", session, "--message", astra.WAKE]
        assert "secret text" not in astra.WAKE
        assert "secret text" in str(event("UserPromptSubmit", astra.WAKE))
        assert not event("PostToolUse")
        event("Stop")
        event("UserPromptSubmit", "/plain")
        speak("second")
        astra.wake_if_idle(root, now + 60000)
        assert len(queued) == 2
        event("UserPromptSubmit", "/plain off")
        other = str(uuid4())
        event("UserPromptSubmit", sid=other)
        assert not event("UserPromptSubmit", astra.WAKE)
        assert (root / "codex.owner").read_text() == other
        event("Stop", sid=other)
        for i in range(5):
            speak(str(i))
            astra.wake_if_idle(root, now + 90000 + i * 40000)
            event("UserPromptSubmit", astra.WAKE, sid=other)
            event("Stop", sid=other)
        assert len(queued) == 7


def test_public_highlight(tmp_path, monkeypatch):
    from uuid import uuid4
    from neon_pet.bus import append_bus_message

    root = tmp_path / "profiles/astra"
    root.mkdir(parents=True)
    (root / "codex.owner").write_text(str(uuid4()))
    bus = tmp_path / "bus.jsonl"
    queued = []
    monkeypatch.setattr(astra.subprocess, "run", lambda args, **kw: queued.append(args))
    with socket.socket(socket.AF_UNIX) as pet:
        pet.bind(str(root / "pet.sock"))
        for author, text in [("user", "@astra-bot"), ("neon", "@claude"), ("user", "ahoj")]:
            append_bus_message(author, text, kind="post", now_ms=100, bus_path=bus)
        astra.wake_if_idle(root, 101)
        assert not queued
        append_bus_message("user", "@Astra! ping", kind="post", now_ms=102, bus_path=bus)
        astra.wake_if_idle(root, 103)
        assert len(queued) == 1 and "ping" not in str(queued)
        content = astra.bus_context(root, 103)
        assert "@Astra! ping" in content and "@claude" in content and "@astra-bot" not in content
        assert not astra.bus_context(root, 104)
