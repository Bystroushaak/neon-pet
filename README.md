# neon-pet

Lightweight PyQt6 X11 desktop pet with bidirectional IPC for CLI AI agents.

## Features

- Frameless, transparent, always-on-top X11 window (`PyQt6`), mouse drag with persisted position, right-click menu.
- Six sprite poses (`idle`, `talking`, `working`, `thinking`, `headpat`, `sleepy`) with a simple 90s two-step idle bob and click hop.
- Speech bubbles controlled directly by agents via a local Unix domain socket (`pet-say`).
- User interaction log (`interactions.jsonl`) fed back into Antigravity `PreInvocation` hooks with per-conversation deduplication.
- Sprite-sheet slicer (`slicer.py`) converting a 3x2 white-background sheet into aligned transparent RGBA PNGs.

## Usage

Run the desktop pet:

```sh
PYTHONPATH=src python3 -m neon_pet.pet
```

Send a speech bubble or change pose:

```sh
pet-say --pose talking "Hello from the desktop!"
pet-say --pose working
pet-say --clear
```

Run tests:

```sh
QT_QPA_PLATFORM=offscreen pytest
```
