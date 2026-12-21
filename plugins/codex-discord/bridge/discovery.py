"""Find a candidate for this thread. Only the server can confirm membership."""

import os
import re
from contextlib import suppress
from pathlib import Path

import psutil

from .codex import BridgeError


def listener(argv):
    # Codex can put global configuration overrides before the subcommand.
    args = iter(argv[1:])
    for word in args:
        if word in ("-c", "--config", "--enable", "--disable"):
            next(args, None)
        elif word == "app-server":
            break
        elif not word.startswith("-"):
            return None
    else:
        return None
    for word in args:
        if word == "--listen":
            return next(args, "")
        if word.startswith("--listen="):
            return word.partition("=")[2]
    return "stdio://"


def ancestor():
    """Inspect only this invocation's ancestors, never other users or workspaces."""
    try:
        # Process.parents() enumerates system PIDs on macOS, which the
        # sandbox can forbid even when this direct parent is accessible.
        pid = os.getppid()
        seen = set()
        while pid > 1 and pid not in seen:
            seen.add(pid)
            process = psutil.Process(pid)
            if process.name().lower() in ("codex", "codex.exe"):
                address = listener(process.cmdline())
                if address is not None:
                    return process.pid, address
                # A standalone CLI may be running its own embedded server.
                break
            pid = process.ppid()
    except (psutil.Error, OSError) as exc:
        raise BridgeError(
            "Cannot inspect the launching process. Thread location unverified. "
            "Check local access or specify the trusted endpoint explicitly."
        ) from exc
    return None, None


def private_socket(path):
    if os.name == "nt":
        raise BridgeError(
            "The Windows bridge cannot join a private Unix socket. Leave this "
            "chat open. For a new shared CLI session, run codex-discord serve "
            'in one terminal and codex-discord local --project "PROJECT_PATH" '
            "in another. Use the installed bridge command in both."
        )
    with suppress(OSError, RuntimeError):
        if path.is_absolute():
            target = path.resolve(strict=True)
            parent = target.parent.stat()
            if (
                target.is_socket()
                and target.stat().st_uid == parent.st_uid == os.getuid()
                and not parent.st_mode & 0o077
            ):
                return target
    raise BridgeError(
        "No accessible private Codex socket at this location. Check local access "
        "or specify the trusted endpoint. Thread location unverified."
    )


def discover(thread):
    """Never infer a different thread's server from this process tree."""
    if thread != os.environ.get("CODEX_THREAD_ID"):
        # A separate operator terminal retains the bridge serve default.
        return None, 46137, None
    pid, address = ancestor()
    if address in ("stdio://", "off"):
        raise BridgeError(
            f"Codex app-server PID {pid} launched this command with "
            f"{'private standard I/O' if address == 'stdio://' else 'its listener disabled'}. "
            "No joinable endpoint advertised. Leave the chat open. For ordinary "
            "Desktop startup see the optional shared launch in the pairing guide; "
            "do not restart or move this chat automatically."
        )
    if address is None or address == "unix://":
        root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        path = root / "app-server-control" / "app-server-control.sock"
        return pid, None, private_socket(path)
    if address.startswith("unix://"):
        return pid, None, private_socket(Path(address[7:]))
    match = re.fullmatch(r"ws://127\.0\.0\.1:([1-9][0-9]{0,4})", address)
    if match and 1024 <= int(match[1]) <= 65535:
        return pid, int(match[1]), None
    raise BridgeError(
        f"Codex app-server PID {pid} has an unsupported listener. "
        "Only private Unix sockets or authenticated local bridge ports can be used."
    )
