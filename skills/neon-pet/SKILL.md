---
name: neon-pet
description: Control the neon-pet X11 desktop avatar (PyQt6) — start-of-session launch and async mini-chat listener, MCP tools `pet_say` and `pet_sprite`, live on-the-fly custom sprite generation and slicing, and mini-chat response rules. Load whenever interacting with the desktop pet, speaking in its bubble, perching on windows, or generating new situational sprites.
---

# neon-pet — X11 Desktop Avatar Skill

`neon-pet` is a PyQt6 X11 desktop pet acting as a live desktop avatar for a CLI AI agent. It sits on windows, speaks in floating bubbles, reacts to lifecycle hooks and clicks, and loads newly generated situational sprites at runtime without restarting.

## Start-of-Session Routine

At the start of an interactive desktop session (when an X11 `DISPLAY` is available):

1. Check whether the desktop pet process is running; if not, launch it detached in the background:
   ```sh
   pgrep -f 'neon-pet$' >/dev/null || nohup setsid ~/.local/bin/neon-pet >/tmp/neon-pet.log 2>&1 < /dev/null &
   ```
   (Note: `neon-pet-mcp` runs separately as the MCP server — match the pet process itself.)
2. Start the async mini-chat inbox listener in the background so messages sent from the pet's popup arrive asynchronously:
   ```sh
   ~/.local/bin/pet-wait-inbox
   ```
   Run it as a normal background task (not an infinite daemon) so the harness wakes you when one message arrives on `~/.local/share/neon-pet/chat_inbox.sock`. After handling a message (and replying via `pet_say`), restart `pet-wait-inbox` to listen for the next one.

## Controlling the Avatar via MCP (Preferred)

Prefer the `neon-pet` MCP server tools over shelling out to `pet-say` (MCP calls avoid triggering shell `PreToolUse` / `working` hooks):

- **`pet_say`**
  - `text`: speech bubble text
  - `pose`: `idle`, `talking`, `working`, `thinking`, `headpat`, `sleepy`, `sitting`, or any loaded custom pose slug
  - `subroutine`: `dance`, `rave`, `celebrate`, `alarm`, `mail`
  - `goto`: `"active"` or a window title substring to walk over and perch on
  - `duration_ms`: optional display duration in milliseconds (`0` = keep until next change)
  - `clear`: `true` to dismiss the current bubble
- **`pet_sprite`**
  - `action: "list"` — list saved custom sprites in `~/.local/share/neon-pet/sprites/custom/`
  - `action: "load"` — register and immediately display a new sprite (`name`, `image_path`, `slice: true`, optional `text` and `duration_ms`)

Fallback CLI when MCP is unavailable:

```sh
pet-say --pose talking "Hello from the desktop!"
pet-say --subroutine rave
pet-say --goto active
pet-say --clear
```

## Generating & Loading Situational Sprites On the Fly

When a moment calls for a pose that does not exist yet (e.g. holding coffee, playing guitar, looking sad next to a post):

1. Generate an image matching the existing character art style using a reference sprite (e.g. `assets/sprites/neon/idle.png` for standing poses or `assets/sprites/neon/sitting.png` for seated poses).
2. Require a **pure solid `#FFFFFF` white background with no drop shadows, no ground shadows, no text, and generous margins** so automated slicing produces clean alpha edges (including enclosed interior white pockets).
3. Load it live with `pet_sprite`:
   - `action: "load"`
   - `name: "<slug>"` (e.g. `"sad"`, `"sitting_coffee"`)
   - `image_path: "<absolute path to PNG/JPEG>"`
   - `slice: true`
   - `duration_ms: 0` (to hold the pose after the turn ends — the `Stop` hook preserves active custom poses)

## Handling Mini-Chat Messages

- Messages arriving via `pet-wait-inbox` (or `[Neon Pet mini-chat]`) come from the small popup next to the pet on the desktop.
- Reply via `pet_say` in **1–3 short plain-text sentences** (no markdown formatting) so the speech bubble stays readable.
- If the user enabled **Screen**, the payload includes a `screen_summary` and a path to the ephemeral PNG in `/tmp/neon-pet-screenshots/` (kept up to 10 files, `0700`); inspect the PNG directly when you need exact visual detail.
- Restart `pet-wait-inbox` after replying so the next message is received asynchronously.
