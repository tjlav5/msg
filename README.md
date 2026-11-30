# imsg-tui

A clean, minimal Terminal UI for macOS Messages powered by [`imsg`](https://github.com/steipete/imsg) and [Textual](https://textual.textualize.io/). Designed to look crisp in macOS built-in **Terminal.app** with zero Nerd Font dependencies.

## Features

- **Real-time messaging**: Streams incoming messages, edits, unsends, and tapback reactions via `imsg watch --json --attachments --reactions`.
- **Contact names everywhere**: Automatically resolves 1:1 and group-chat participant names from your local macOS Contacts via `imsg`.
- **Attachments**: Inline attachment chips clickable (or press `o`) to open in macOS Preview, plus `Ctrl+A` to attach files (supports Finder drag-and-drop).
- **Quick switcher & history search (`Ctrl+K`)**: Filter conversations live or press `Enter` to search local Messages history.
- **Themes (`Ctrl+T`)**: Cycle through `textual-dark`, `catppuccin-mocha`, `tokyo-night`, `nord`, `textual-light`, and `textual-ansi`.
- **Demo mode (`--demo`)**: Preview the full UI with sample conversations without Messages database access.

## Requirements

- macOS with [`imsg`](https://github.com/steipete/imsg) installed (`brew install steipete/tap/imsg`)
- [`uv`](https://docs.astral.sh/uv/) (Python 3.14+)
- **Full Disk Access** and **Contacts** permissions granted to your terminal in *System Settings → Privacy & Security*

## Quick Start

```bash
# Try it immediately in demo mode
uv run main.py --demo

# Run against live Messages
uv run main.py

# Install globally as `msg` (editable)
uv tool install --editable .
msg
```

## Shortcuts

| Key | Action |
|---|---|
| `j` / `k` or `↑` / `↓` | Navigate chats |
| `Enter` / `Tab` | Focus composer / send message |
| `/` | Filter sidebar chats |
| `Ctrl+K` | Quick switcher & full history search |
| `Ctrl+N` | Start a new conversation |
| `Ctrl+A` | Attach a file |
| `o` | Open latest attachment in Preview |
| `Ctrl+U` | Toggle unread-only filter |
| `Ctrl+B` | Toggle sidebar |
| `Ctrl+T` | Cycle color theme |
| `Ctrl+R` | Refresh chats & thread |
| `?` | Keyboard shortcuts help |
| `Ctrl+Q` | Quit |

## Native macOS Dock / Menu Bar Button

See [`scripts/open-imsg.applescript`](scripts/open-imsg.applescript) to create a 1-action Apple Shortcut (`Run AppleScript`) and add it via **File → Add to Dock** or **Pin in Menu Bar**.

## Tests

```bash
uv run pytest
```
