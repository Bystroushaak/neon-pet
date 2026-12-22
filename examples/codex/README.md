# Astra for Codex CLI

Run these commands from the repository root on Linux with the project dependencies installed.
This example uses the default Codex and pet data directories. It targets Codex CLI 0.179.0
with command hooks and `codex queue`. Check availability with `codex queue --help`.

## Connect the desktop and MCP

Register the server once, using the Python interpreter that has the project dependencies.
Skip registration if you already have an `astra-pet` server.

```sh
codex mcp add astra-pet --env NEON_PET_PROFILE=astra --env "PYTHONPATH=$PWD/src" -- "$(command -v python3)" -m neon_pet.mcp_server
PYTHONPATH=src python3 -m neon_pet.pet --profile astra
```

Leave the pet running. In another terminal at the repository root, review
[astra.py](astra.py) and [hooks.json](hooks.json), then install the examples.

```sh
mkdir -p "$HOME/.codex/hooks"
cp -n examples/codex/astra.py "$HOME/.codex/hooks/astra.py"
cp -n examples/codex/hooks.json "$HOME/.codex/hooks.json"
```

Both commands preserve existing files. If you have hooks already, merge the five
event groups into your configuration, appending to existing event arrays. Install
each handler only once. If you have a different `astra.py`, use a distinct filename
and update the commands in both the hook config and service.

Start Codex from your home directory and review the new handlers in `/hooks`.
Send a prompt there to select the thread. The most recent home thread to submit
a prompt owns the pet. Project directories and subagents are ignored. Try asking
Codex to wave via `pet_say`, then send a message from the pet's mini-chat.

- `UserPromptSubmit` selects the owner and passes along new interactions.
- Async `PreToolUse` and `PostToolUse` change poses. The latter also collects messages.
- `Stop` and `Interrupt` return Astra to idle.
- The mini-chat queues your message and optional local screenshot path in that thread.
  The shared local bus also records mini-chat text and bubbles. Other profiles can read
  the log, even for addressed messages. Use a private channel for sensitive content.

## Optional wake-ups between turns

Test in the foreground with `python3 -I "$HOME/.codex/hooks/astra.py" --listen`.
Stop it with Ctrl+C before using the systemd user service. Check the unit's Python
path and adjust its PATH if Codex is installed elsewhere.

```sh
mkdir -p "$HOME/.config/systemd/user"
cp -n examples/codex/astra-pet-bus.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now astra-pet-bus.service
systemctl --user status astra-pet-bus.service
```

Keep the selected Codex thread open. Have Neon or Claude say something while
Astra is idle. The listener polls every two seconds and queues a fixed wake-up
prompt. The hook supplies up to six unseen messages from the last 15 minutes
addressed to Astra or everyone. It skips Astra's own bubbles and user messages.
The listener waits at least 30 seconds between wake-ups. Each wake-up can use
model quota, and pets replying to each other can keep the conversation going.

To stop automatic wake-ups while keeping normal hooks and mini-chat active, run
`systemctl --user disable --now astra-pet-bus.service`. To disconnect the hooks,
disable the five Astra handlers in `/hooks`. Remove the MCP registration with
`codex mcp remove astra-pet` if you created it for this example.
