# handy-opencode-mcp

Local daemon that bridges [Handy](https://handy.ai/) speech-to-text transcriptions into the [OpenCode](https://opencode.ai/) TUI prompt via MCP.

Speak into Handy. Your words appear in the OpenCode input box, ready to edit before you press Enter.

---

## How it works

1. Watches Handy's `history.db` SQLite database for new transcription rows (mtime polling, no writes).
2. On each new entry, discovers the active OpenCode HTTP port via process inspection.
3. POSTs the transcription text to OpenCode's `/tui/append-prompt` endpoint.
4. Optionally auto-submits via `/tui/submit-prompt` (disabled by default — see `--no-submit`).

All traffic is `127.0.0.1` only. No internet access, no external dependencies, stdlib Python only.

---

## Requirements

- Python 3.11+
- [Handy](https://handy.ai/) installed and running
- [OpenCode](https://opencode.ai/) v0.1+ (requires TUI HTTP API)

Supported platforms:

- Windows 10/11
- macOS (Intel and Apple Silicon)
- Linux (x64)

---

## Installation

Install with pip (outside any virtualenv):

```bash
pip install --user -e "path/to/handy-opencode-mcp"
```

Confirm the executable is available:

```bash
handy-opencode-mcp --help
```

If `handy-opencode-mcp` is not found, add the user Scripts/bin directory to your PATH:

- Windows: `%APPDATA%\Python\Python3xx\Scripts`
- macOS / Linux: `~/.local/bin`

---

## Usage

```
handy-opencode-mcp [options]

Options:
  -d, --directory DIR   OpenCode project directory for session routing
                        (default: current working directory)
  --db PATH             Path to Handy history.db (default: platform-specific)
  --poll-interval SECS  Seconds between mtime checks (default: 1.0, min: 0.5)
  --no-submit           Append text to prompt but do not auto-submit;
                        press Enter yourself to send
  --mcp                 Run as MCP stdio server (auto-started by OpenCode)
  -v, --verbose         Enable debug logging
```

### Standalone

```bash
handy-opencode-mcp --directory /path/to/your/project --no-submit
```

### As an OpenCode MCP plugin (recommended)

Add to `~/.config/opencode/opencode.json`:

```json
{
  "mcp": {
    "handy-opencode-mcp": {
      "type": "local",
      "command": ["handy-opencode-mcp", "--mcp", "--no-submit",
                  "--directory", "/path/to/your/project"]
    }
  }
}
```

If `handy-opencode-mcp` is not on your PATH, use the full absolute path to the executable.

OpenCode will start the daemon automatically on launch and stop it on exit.

---

## State

Last-seen transcription ID is persisted to a platform-specific location:

- Windows: `%APPDATA%\handy-opencode-mcp\state.json`
- macOS: `~/Library/Application Support/handy-opencode-mcp/state.json`
- Linux: `~/.config/handy-opencode-mcp/state.json`

Delete this file to replay all existing transcriptions on next start.

---

## Licence

MIT — see [LICENSE](LICENSE).

---

## Attribution

Built with assistance from Claude (Anthropic) via [OpenCode](https://opencode.ai/).
