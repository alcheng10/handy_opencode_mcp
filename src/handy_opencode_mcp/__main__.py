"""handy-opencode-mcp: voice bridge daemon entry point."""

import argparse
import json
import logging
import os
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from handy_opencode_mcp import __version__
from handy_opencode_mcp.discovery import discover_opencode_port

log = logging.getLogger("handy_opencode_mcp")

_shutdown = False


def _default_handy_db() -> str:
    """Return the default Handy history database path.

    :return: Platform-appropriate default path to history.db.
    :rtype: str
    """
    if sys.platform == "win32":
        return str(Path(os.environ["APPDATA"]) / "com.pais.handy" / "history.db")
    if sys.platform == "darwin":
        return str(Path.home() / "Library" / "Application Support" / "com.pais.handy" / "history.db")
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return str(config_home / "com.pais.handy" / "history.db")


def _default_state_dir() -> Path:
    """Return the default Handy Bridge state directory.

    :return: Platform-appropriate directory for state files.
    :rtype: Path
    """
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "handy-opencode-mcp"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "handy-opencode-mcp"
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return config_home / "handy-opencode-mcp"


def _handle_signal(signum: int, _frame: object) -> None:
    """Set shutdown flag on SIGINT or SIGBREAK."""
    global _shutdown  # noqa: PLW0603
    _shutdown = True
    log.info("Shutting down gracefully...")


def _load_state(state_path: Path) -> int:
    """Load last_seen_id from state file.

    :param state_path: Path to the state JSON file.
    :return: The last seen transcription id, or 0 if not available.
    :rtype: int
    """
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        last_id = data["last_seen_id"]
        log.debug("Loaded state: last_seen_id=%d", last_id)
        return last_id
    except (FileNotFoundError, KeyError, json.JSONDecodeError, ValueError):
        log.debug("No valid state file at %s", state_path)
        return 0


def _save_state(state_path: Path, last_seen_id: int) -> None:
    """Persist last_seen_id to state file.

    :param state_path: Path to the state JSON file.
    :param last_seen_id: The id to persist.
    """
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"last_seen_id": last_seen_id}),
        encoding="utf-8",
    )
    log.debug("Saved state: last_seen_id=%d", last_seen_id)


def _init_last_seen_id(db_path: str, state_path: Path) -> int:
    """Determine the starting last_seen_id.

    Loads from state file if available, otherwise queries the database
    for the current maximum id so only NEW transcriptions are processed.

    :param db_path: Path to the Handy history database.
    :param state_path: Path to the state JSON file.
    :return: The starting last_seen_id.
    :rtype: int
    """
    last_id = _load_state(state_path)
    if last_id > 0:
        return last_id

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON")
        row = conn.execute(
            "SELECT MAX(id) FROM transcription_history"
        ).fetchone()
        conn.close()
        max_id = row[0] if row and row[0] is not None else 0
        log.info("No state file; starting from current max id=%d", max_id)
        _save_state(state_path, max_id)
        return max_id
    except (sqlite3.OperationalError, FileNotFoundError) as exc:
        log.warning("Cannot read DB for initial id: %s", exc)
        return 0


def _query_new_rows(
    db_path: str, last_seen_id: int
) -> list[tuple[int, str]]:
    """Query transcription_history for rows newer than last_seen_id.

    :param db_path: Path to the Handy history database.
    :param last_seen_id: Only return rows with id greater than this.
    :return: List of (id, transcription_text) tuples, ordered by id.
    :rtype: list[tuple[int, str]]
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    rows = conn.execute(
        "SELECT id, transcription_text "
        "FROM transcription_history "
        "WHERE id > ? ORDER BY id ASC",
        (last_seen_id,),
    ).fetchall()
    conn.close()
    return rows


def _dispatch(port: int, directory: str, text: str, submit: bool = True) -> bool:
    """Send transcription text to OpenCode TUI via HTTP.

    Posts to /tui/append-prompt and optionally /tui/submit-prompt.

    :param port: OpenCode HTTP port.
    :param directory: Project directory for session routing.
    :param text: Transcription text to send.
    :param submit: If True, also POST submit-prompt after appending.
    :return: True if all requests succeeded, False otherwise.
    :rtype: bool
    """
    base = f"http://127.0.0.1:{port}"
    encoded_dir = urllib.request.quote(directory, safe=":/\\")

    payload = json.dumps({"text": text}).encode("utf-8")
    append_url = f"{base}/tui/append-prompt?directory={encoded_dir}"
    submit_url = f"{base}/tui/submit-prompt?directory={encoded_dir}"

    try:
        req = urllib.request.Request(
            append_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5)
        log.debug("Appended prompt to OpenCode")

        if submit:
            req2 = urllib.request.Request(submit_url, method="POST")
            urllib.request.urlopen(req2, timeout=5)
            log.debug("Submitted prompt to OpenCode")
        return True
    except (urllib.error.URLError, ConnectionError, OSError) as exc:
        log.warning("Failed to send to OpenCode: %s", exc)
        return False


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser.

    :return: Configured ArgumentParser.
    :rtype: argparse.ArgumentParser
    """
    parser = argparse.ArgumentParser(
        prog="handy-opencode-mcp",
        description="Voice bridge: Handy speech-to-text to OpenCode TUI (MCP plugin)",
    )
    parser.add_argument(
        "--directory", "-d",
        default=os.getcwd(),
        help="OpenCode project directory for session routing (default: cwd)",
    )
    parser.add_argument(
        "--db",
        default=_default_handy_db(),
        help="Path to Handy history.db (default: platform-specific)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=1.0,
        help="Seconds between mtime checks (default: 1.0, min: 0.5)",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Run as MCP stdio server (auto-started by OpenCode)",
    )
    parser.add_argument(
        "--no-submit",
        action="store_true",
        help="Append transcription to prompt but do not auto-submit (press Enter yourself)",
    )
    return parser


def _watcher_loop(
    db_path: str,
    directory: str,
    poll_interval: float,
    state_path: Path,
    submit: bool = True,
) -> None:
    """Run the mtime-based watcher loop until _shutdown is set.

    :param db_path: Path to the Handy history database.
    :param directory: OpenCode project directory for session routing.
    :param poll_interval: Seconds between mtime checks.
    :param state_path: Path to the state JSON file.
    :param submit: If False, append text but do not auto-submit the prompt.
    """
    last_seen_id = _init_last_seen_id(db_path, state_path)
    log.info("Last seen ID: %d", last_seen_id)

    last_mtime: float = 0.0
    has_pending = False
    cached_port: int | None = None

    while not _shutdown:
        # Check if DB exists
        if not os.path.isfile(db_path):
            log.info("Handy DB not found at %s, waiting...", db_path)
            time.sleep(poll_interval)
            continue

        # Mtime-based gating (skip if no pending retries)
        if not has_pending:
            try:
                mtime = os.stat(db_path).st_mtime
            except OSError:
                time.sleep(poll_interval)
                continue

            if mtime == last_mtime:
                time.sleep(poll_interval)
                continue
            last_mtime = mtime
            log.debug("DB mtime changed: %.2f", mtime)

        # Query for new rows
        try:
            rows = _query_new_rows(db_path, last_seen_id)
        except sqlite3.OperationalError as exc:
            log.warning("DB locked or error: %s", exc)
            time.sleep(poll_interval)
            continue

        if not rows:
            has_pending = False
            time.sleep(poll_interval)
            continue

        # Discover OpenCode port
        if cached_port is None:
            cached_port = discover_opencode_port()
            if cached_port is not None:
                log.info("Discovered OpenCode on port %d", cached_port)

        if cached_port is None:
            log.warning("OpenCode not found, will retry next cycle")
            has_pending = True
            time.sleep(poll_interval)
            continue

        # Dispatch each row sequentially
        all_ok = True
        new_last_id = last_seen_id
        for row_id, text in rows:
            if _shutdown:
                break
            preview = text[:50] + "..." if len(text) > 50 else text
            log.info("New transcription (id=%d): %s", row_id, preview)

            if _dispatch(cached_port, directory, text, submit=submit):
                log.info("Sent to OpenCode (id=%d)", row_id)
                new_last_id = row_id
            else:
                log.warning("Dispatch failed at id=%d, will retry", row_id)
                cached_port = None  # Force re-discovery next cycle
                all_ok = False
                break

        if new_last_id > last_seen_id:
            last_seen_id = new_last_id
            _save_state(state_path, last_seen_id)

        has_pending = not all_ok
        time.sleep(poll_interval)

    # Clean shutdown
    _save_state(state_path, last_seen_id)
    log.info("Shutdown complete. Last seen ID: %d", last_seen_id)


def _mcp_write(msg: dict) -> None:
    """Write a JSON-RPC message to stdout for MCP communication.

    :param msg: JSON-serialisable dict to send.
    """
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def _run_mcp_handler() -> None:
    """Handle MCP stdio JSON-RPC protocol until stdin closes.

    Responds to MCP lifecycle requests (initialize, tools/list,
    resources/list, prompts/list, ping). Any other request with an id
    receives a method-not-found error. Notifications (no id) are ignored.
    Sets the global ``_shutdown`` flag when stdin is closed so the watcher
    thread exits cleanly.
    """
    global _shutdown  # noqa: PLW0603
    try:
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            msg_id = msg.get("id")
            method = msg.get("method", "")
            if method == "initialize":
                protocol = msg.get("params", {}).get("protocolVersion", "2024-11-05")
                _mcp_write({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": protocol,
                        "capabilities": {},
                        "serverInfo": {"name": "handy-opencode-mcp", "version": __version__},
                    },
                })
            elif method == "tools/list" and msg_id is not None:
                _mcp_write({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": []}})
            elif method == "resources/list" and msg_id is not None:
                _mcp_write({"jsonrpc": "2.0", "id": msg_id, "result": {"resources": []}})
            elif method == "prompts/list" and msg_id is not None:
                _mcp_write({"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": []}})
            elif method == "ping" and msg_id is not None:
                _mcp_write({"jsonrpc": "2.0", "id": msg_id, "result": {}})
            elif msg_id is not None:
                # Unknown request — respond with method-not-found so caller doesn't hang
                _mcp_write({
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": "Method not found"},
                })
    except (EOFError, OSError):
        pass
    finally:
        _shutdown = True
        log.info("MCP stdin closed, shutting down watcher")


def main() -> None:
    """Entry point for the handy-bridge console script."""
    parser = _build_parser()
    args = parser.parse_args()

    poll_interval = max(0.5, args.poll_interval)
    db_path = args.db
    directory = os.path.abspath(args.directory)
    submit = not args.no_submit

    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(message)s",
        level=logging.DEBUG if args.verbose else logging.INFO,
        stream=sys.stderr,
    )

    state_dir = _default_state_dir()
    state_path = state_dir / "state.json"

    log.info("handy-opencode-mcp v%s", __version__)
    log.info("Watching: %s", db_path)
    log.info("Target directory: %s", directory)
    log.info("Poll interval: %.1fs", poll_interval)
    log.info("State file: %s", state_path)

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _handle_signal)

    if args.mcp:
        watcher_thread = threading.Thread(
            target=_watcher_loop,
            args=(db_path, directory, poll_interval, state_path, submit),
            daemon=True,
        )
        watcher_thread.start()
        _run_mcp_handler()
        watcher_thread.join(timeout=5)
    else:
        _watcher_loop(db_path, directory, poll_interval, state_path, submit)
