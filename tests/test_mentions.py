import json
import socket

from neon_pet.bus import append_bus_message, read_bus_messages, MAX_BUS_AGE_MS
from neon_pet.mentions import poll, recipients
from neon_pet.claude_hook import has_unseen_pet_message


def test_recipients():
    entry = dict(text="x@neon.net @Neon. @neon @CLAUDE, @astra @astra-x", kind="post", to="all")
    entry["from"] = "astra"
    assert recipients(entry) == {"neon", "claude"}
    assert not recipients(dict(entry, to="neon"))
    assert not recipients(dict(entry, kind="chat"))
    assert not recipients(dict(entry, text="x@neon @neon.foo @neon_ @neon-x @neon2"))
    assert recipients(dict(entry, kind="say", text="@Neon!")) == {"neon"}


def test_wake_batch_retry_and_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("NEON_PET_DATA_DIR", str(tmp_path))
    append_bus_message("user", "@neon historical", kind="post", now_ms=100)
    poll(tmp_path, 100)
    append_bus_message("user", "@neon @Neon @claude ping", kind="post", now_ms=101)
    append_bus_message("astra", "@neon ping", now_ms=102)
    poll(tmp_path, 102)  # nobody listening yet
    assert not has_unseen_pet_message("test", 102)
    before = read_bus_messages()
    for profile, times in (("neon", [101, 102]), ("claude", [101])):
        folder = tmp_path if profile == "neon" else tmp_path / "profiles" / profile
        folder.mkdir(parents=True, exist_ok=True)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(folder / "chat_inbox.sock"))
            server.listen()
            server.settimeout(0.5)
            poll(tmp_path, 103)
            with server.accept()[0] as c:
                wake = json.loads(c.recv(4096))
            assert wake["kind"] == "pet_bus_mention"
            assert [r["at"] for r in wake["mentions"]] == times
            assert "ping" not in str(wake)
            poll(tmp_path, 104)
            import select
            assert not select.select([server], [], [], 0)[0]
    assert read_bus_messages() == before
    assert all(m["to"] == "all" for m in before)
    poll(tmp_path, 105 + MAX_BUS_AGE_MS)
    assert json.loads((tmp_path / "mention-wakes.json").read_text()) == []
