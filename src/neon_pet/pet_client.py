"""Pet bus views and isolated mini-chat delivery."""

import sys
from datetime import UTC, datetime
from typing import NamedTuple

from neon_pet.bus import append_bus_message, read_bus_messages
from neon_pet.paths import set_profile_name

BUS = "pet:all"
PETS = {
    BUS: "#pet-bus",
    **{"pet:" + name: "@" + name for name in ("neon", "astra", "claude")},
}


class Message(NamedTuple):
    at: str
    actor: str
    target: str
    text: str
    action: str


def views():
    result = {key: [] for key in PETS}
    for row in read_bus_messages(limit=0):
        at = datetime.fromtimestamp(row["at"] / 1000, UTC).isoformat()
        msg = Message(at, row["from"], row["to"], row["text"], row["kind"])
        result[BUS].append(msg)
        for key in PETS:
            if key != BUS and key[4:] in (msg.actor, msg.target):
                result[key].append(msg)
    return result


def deliver(key, text):
    if (
        key not in PETS
        or not text.strip()
        or text.strip() in ("...", "Looking at screen...")
    ):
        raise ValueError("Tento text pet bus nepřijímá.")
    profile = key[4:]
    if key == BUS:
        if not append_bus_message("user", text, kind="post"):
            raise RuntimeError("Zápis na pet bus se nezdařil.")
        return
    set_profile_name(profile)
    from neon_pet.chat import AgyChatWorker
    from neon_pet.say import send_command

    worker = AgyChatWorker(text, profile=profile)
    failures, replies, accepted = [], [], []
    worker.failed.connect(failures.append)
    worker.replied.connect(replies.append)
    worker.delivered_to_inbox.connect(lambda: accepted.append(True))
    # Already running in a separate process. Collect synchronous signals here.
    worker.run()
    if failures or not (accepted or replies):
        raise RuntimeError(failures[0] if failures else "Chybí potvrzení doručení.")
    if not append_bus_message("user", text, target=profile, kind="chat"):
        print("Doručeno, ale zápis na pet bus selhal.", file=sys.stderr)
    for reply in replies:
        try:
            send_command({"cmd": "say", "text": reply, "pose": "talking"})
        except (OSError, RuntimeError, ValueError):
            if not append_bus_message(profile, reply, kind="say"):
                print("Odpověď se nepodařilo uložit: " + reply, file=sys.stderr)


if __name__ == "__main__":
    try:
        deliver(sys.argv[1], sys.stdin.buffer.read().decode())
    except (OSError, RuntimeError, ValueError) as err:
        sys.exit(str(err))
