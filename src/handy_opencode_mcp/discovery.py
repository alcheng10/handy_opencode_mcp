"""OpenCode process discovery for port detection."""

import json
import logging
import re
import subprocess
import sys

log = logging.getLogger(__name__)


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

    for entry in entries:
        cmd = entry.get("CommandLine", "") or ""
        match = re.search(r"--port\s+(\d+)", cmd)
        if match:
            return int(match.group(1))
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

    for line in result.stdout.splitlines():
        match = re.search(r"--port\s+(\d+)", line)
        if match:
            return int(match.group(1))
    return None


def discover_opencode_port() -> int | None:
    """Discover the HTTP port of a running OpenCode instance.

    Uses platform-specific process inspection to find opencode and
    extract the ``--port`` flag from its command line.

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
