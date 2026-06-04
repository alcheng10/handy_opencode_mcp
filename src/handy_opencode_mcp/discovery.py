"""OpenCode process discovery for port detection."""

import json
import logging
import re
import socket
import subprocess
import sys

log = logging.getLogger(__name__)

# Default port opencode uses when started without --port
_DEFAULT_PORT = 4096


def _port_open(port: int) -> bool:
    """Return True if something is listening on 127.0.0.1:<port>.

    :param port: TCP port to probe.
    :rtype: bool
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _discover_windows() -> int | None:
    """Discover OpenCode port on Windows via WMI.

    :return: Port number if found, None otherwise.
    :rtype: int | None
    """
    try:
        result = subprocess.run(
            [
                "powershell", "-NoProfile", "-Command",
                "Get-CimInstance Win32_Process "
                "-Filter \"Name='opencode.exe' or Name='opencode-cli.exe'\" "
                "| Select-Object ProcessId, CommandLine "
                "| ConvertTo-Json",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        log.warning("Process discovery timed out")
        return None
    except FileNotFoundError:
        log.error("PowerShell not found on this system")
        return None

    stdout = result.stdout.strip()
    if not stdout:
        return None

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        log.warning("Failed to parse process list JSON: %s", stdout[:200])
        return None

    if isinstance(data, dict):
        entries = [data]
    elif isinstance(data, list):
        entries = data
    else:
        return None

    opencode_running = False
    for entry in entries:
        cmd = entry.get("CommandLine", "") or ""
        if "opencode" in cmd.lower():
            opencode_running = True
        match = re.search(r"--port\s+(\d+)", cmd)
        if match:
            return int(match.group(1))

    # opencode is running but was started without --port; fall back to default
    if opencode_running and _port_open(_DEFAULT_PORT):
        log.debug("No --port flag found; falling back to default port %d", _DEFAULT_PORT)
        return _DEFAULT_PORT
    return None


def _discover_unix() -> int | None:
    """Discover OpenCode port on macOS/Linux via pgrep.

    :return: Port number if found, None otherwise.
    :rtype: int | None
    """
    try:
        result = subprocess.run(
            ["pgrep", "-af", "opencode"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        log.warning("pgrep not available or timed out")
        return None

    # Take the LAST match (highest PID = newest opencode instance).
    # pgrep returns results in PID order, so the oldest instance comes
    # first.  When multiple shells / VS Code terminals are open there
    # are often stale opencode processes whose HTTP servers are no
    # longer serving.
    last_port: int | None = None
    opencode_running = False
    for line in result.stdout.splitlines():
        if re.search(r"\bopencode\b", line):
            opencode_running = True
        match = re.search(r"--port\s+(\d+)", line)
        if match:
            last_port = int(match.group(1))

    if last_port is not None:
        return last_port

    # opencode is running but was started without --port; fall back to default
    if opencode_running and _port_open(_DEFAULT_PORT):
        log.debug("No --port flag found; falling back to default port %d", _DEFAULT_PORT)
        return _DEFAULT_PORT
    return None


def discover_opencode_port() -> int | None:
    """Discover the HTTP port of a running OpenCode instance.

    Uses platform-specific process inspection to find opencode and
    extract the ``--port`` flag from its command line.  If opencode is
    running but was started without ``--port`` (TUI mode default), falls
    back to probing the default port (4096).

    :return: Port number if found, None otherwise.
    :rtype: int | None
    """
    if sys.platform == "win32":
        port = _discover_windows()
    else:
        port = _discover_unix()

    if port is not None:
        log.debug("Discovered OpenCode on port %d", port)
    else:
        log.debug("No OpenCode process with --port flag found")
    return port
