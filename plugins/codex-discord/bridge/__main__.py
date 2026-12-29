"""Run from the plugin directory or repository root with python -m bridge."""

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import uuid
from contextlib import ExitStack
from pathlib import Path

from websockets.exceptions import WebSocketException

from . import REPO_ROOT
from .codex import BridgeError, connected
from .control import Control, election, request
from .discovery import discover, private_socket
from .hub import Hub
from .storage import directory, prompt, read, read_bot_token, save_bot_token, store

LOCAL_ENV = "CODEX_BRIDGE_LOCAL_BEARER"


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "local", "check", "probe", "run", "status", "stop"):
        sub = commands.add_parser(name)
        if name == "check":
            sub.description = (
                "Discover this conversation's server using CODEX_THREAD_ID and verify "
                "the live thread without connecting to Discord. In a separate terminal "
                "supply --thread and the known --port or --unix-socket."
            )
        target = sub.add_mutually_exclusive_group()
        target.add_argument("--port", type=int)
        if name not in ("serve", "local"):
            target.add_argument(
                "--unix-socket", type=Path, help="Existing private Unix socket"
            )
        if name in ("local", "check", "run", "stop"):
            current = os.environ.get("CODEX_THREAD_ID") if name == "check" else None
            sub.add_argument(
                "--thread",
                type=uuid.UUID,
                default=current,
                required=name != "local" and not bool(current),
            )
        if name in ("local", "probe", "run"):
            sub.add_argument("--project", type=Path, required=True)
        if name == "local" and os.name == "nt":
            sub.add_argument(
                "--start-server",
                action="store_true",
                help="Start a private background server for the lifetime of this CLI",
            )
        if name in ("probe", "run"):
            sub.add_argument("--bot", type=int, required=True)
            sub.add_argument(
                "--share-bot",
                action="store_true",
                help="Allow other opted-in routes to use this bot in different channels",
            )
            sub.add_argument(
                "--token-file", type=Path, help="Absolute path outside both workspaces"
            )
            sub.add_argument("--guild", type=int, required=True)
            sub.add_argument("--channel", type=int, required=True)
        if name == "probe":
            sub.add_argument(
                "--remember",
                action="store_true",
                help="After verification save the token in a private plain-text file for this bot",
            )
        if name == "run":
            sub.add_argument(
                "--user",
                type=int,
                required=True,
                help="Discord app owner's numeric user ID",
            )
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument(
                "--approvals",
                action="store_true",
                help="Allow owner-only one-time command decisions",
            )
            mode.add_argument(
                "--all-approvals",
                action="store_true",
                help="Also enable owner-only permission, file, policy, MCP and input decisions",
            )
    a = parser.parse_args(argv)
    if getattr(a, "thread", None):
        a.thread = str(a.thread)
    a.unix_socket = getattr(a, "unix_socket", None)
    if a.unix_socket:
        a.unix_socket = private_socket(a.unix_socket)
    elif a.port is None and a.command not in ("check", "run"):
        a.port = 46137
    if a.port is not None and not 1024 <= a.port <= 65535:
        parser.error("Choose an unprivileged TCP port.")
    a.endpoint = endpoint(a)
    if hasattr(a, "project"):
        try:
            a.project = a.project.resolve(strict=True)
            valid = a.project.is_dir()
        except OSError:
            valid = False
        if not valid:
            parser.error("Choose an existing project directory.")
    if getattr(a, "token_file", None) is not None:
        if getattr(a, "remember", False):
            parser.error("Use --remember or an existing --token-file, not both.")
        roots = (REPO_ROOT, a.project)
        if not a.token_file.is_absolute() or any(
            a.token_file.resolve().is_relative_to(r) for r in roots
        ):
            parser.error(
                "Choose an absolute token file outside both the repository and project."
            )
    return a


def endpoint(a):
    if a.unix_socket:
        return "unix://" + str(a.unix_socket)
    return f"ws://127.0.0.1:{a.port}" if a.port else None


def codex_executable():
    selected = os.environ.get("CODEX_DISCORD_CODEX")
    base = Path.home() / ".codex-discord"
    if not selected and Path(sys.prefix).parent == base:
        try:
            info = json.loads((base / "runtime.json").read_text(encoding="utf-8"))
            selected = info.get("codex")
        except (OSError, ValueError, AttributeError):
            raise BridgeError(
                "Cannot read the installer record. Rerun setup."
            ) from None
    if not selected:
        found = shutil.which("codex")
        if found:
            return found
    elif isinstance(selected, str):
        path = Path(selected)
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return selected
    raise BridgeError(
        "Cannot find the selected Codex CLI. Rerun the installer or set "
        "CODEX_DISCORD_CODEX to the absolute CLI path."
    )


def local_command(a, state):
    exe = codex_executable()
    path = state / f"server-{a.port}.key"
    if a.command == "serve" and os.name != "nt":
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        store(path, token)
        try:
            return subprocess.call(
                [
                    exe,
                    "app-server",
                    "--listen",
                    a.endpoint,
                    "--ws-auth",
                    "capability-token",
                    "--ws-token-sha256",
                    digest,
                ]
            )
        finally:
            if read(path) == token:
                path.unlink()
    with ExitStack() as stack:
        if os.name == "nt" and (a.command == "serve" or a.start_server):
            from .relay import loopback_server, windows_job

            windows_job()
            child, address, token = stack.enter_context(
                loopback_server(
                    [exe, "app-server"], state, a.port, background=a.command == "local"
                )
            )
            if a.command == "serve":
                print(
                    f"Server ready at {address}. Keep this terminal open.", flush=True
                )
                return child.wait()
            print(
                f"Server ready at {address}. Exiting this CLI stops the server.",
                flush=True,
            )
        else:
            token = read(path)
            if not token:
                raise BridgeError("Start the local bridge server first.")
        command = [exe, "--remote", a.endpoint, "--remote-auth-token-env", LOCAL_ENV]
        if a.thread:
            command.extend(["resume", a.thread])
        elif os.name == "nt":
            # A remote Windows thread otherwise inherits the server's working directory.
            command.extend(["--cd", str(a.project)])
        return subprocess.call(
            command, env={**os.environ, LOCAL_ENV: token}, cwd=a.project
        )


def check_project(a, state):
    if hasattr(a, "project") and state.resolve().is_relative_to(a.project):
        raise BridgeError(
            "Use a project that does not contain the bridge's private state."
        )


async def dispatch(hub, payload):
    try:
        args = parse(payload["argv"])
    except SystemExit as exc:
        raise BridgeError("Invalid bridge request.") from exc
    if args.endpoint != hub.endpoint:
        raise BridgeError("Wrong Codex endpoint. No changes made.")
    check_project(args, hub.state)
    if args.command == "status":
        return hub.status()
    if args.command == "stop":
        return await hub.stop(args.thread)
    if args.command not in ("run", "probe"):
        raise BridgeError("Unexpected bridge operation.")
    token = payload.get("token")
    if args.command == "run" and args.thread in hub.routes:
        return await hub.attach(args, token)
    if not token:
        token = read_bot_token(args.token_file or hub.state / f"bot-{args.bot}.key")
        if not token and (args.token_file or token is not None):
            raise BridgeError("The specified token file is missing or empty.")
    if not token and args.share_bot and args.bot in hub.links:
        token = hub.links[args.bot].token
    if not token:
        return None
    if args.command == "probe":
        return await hub.probe(args, token)
    return await hub.attach(args, token)


async def manage(a, state, payload, record, bearer):
    hub = Hub(state, a.endpoint, bearer)
    if a.command == "probe":
        result = await dispatch(hub, payload)
        if result is None:
            raise BridgeError("Credential disappeared. Repeat setup.")
        return result
    control = Control(lambda data: dispatch(hub, data))
    await control.listen(record)
    try:
        try:
            result = await dispatch(hub, payload)
            if result is None:
                raise BridgeError("Credential disappeared. Repeat setup.")
            print(f"Registered bridge PID {os.getpid()}. {result}", flush=True)
        except BridgeError as exc:
            # A concurrent caller may already own another successful route.
            await control.drained.wait()
            if not hub.routes:
                raise
            print(
                f"Initial registration failed: {exc} Other routes remain active.",
                flush=True,
            )
        print(
            "Keep this terminal open. Use stop --thread UUID for one route; Ctrl+C stops all.",
            flush=True,
        )
        while True:
            await hub.idle.wait()
            await control.drained.wait()
            if not hub.routes:
                if hub.last_error is not None:
                    raise hub.last_error
                break
    finally:
        await control.close()
        await hub.close()
    return "No routes remain. Bridge stopped."


async def invoke(a, state, payload, *, bearer):
    while True:
        with election(state, a.endpoint) as (record, owner):
            if not owner:
                message = await request(record, payload)
                if message is not None:
                    return f"Existing bridge: {message}"
            elif a.command in ("status", "stop"):
                return "No bridge registered for this Codex endpoint."
            elif (
                a.token_file
                or payload.get("token")
                or (state / f"bot-{a.bot}.key").exists()
            ):
                if a.command == "run":
                    return await manage(a, state, payload, record, bearer)
                break
        # Never hold the endpoint lease while waiting for an operator.
        payload["token"] = prompt()
    # A standalone probe has its own bot/channel locks and no manager listener.
    return await manage(a, state, payload, record, bearer)


async def check_thread(args):
    """Verify membership and keep the verified server key local to this process."""
    pid = None
    if not args.endpoint:
        pid, args.port, args.unix_socket = discover(args.thread)
        args.endpoint = endpoint(args)
    bearer = None
    if not args.unix_socket:
        state = directory(create=False)
        bearer = read(state / f"server-{args.port}.key")
        if not bearer:
            raise BridgeError(
                "No bridge server key for that port. Check the endpoint; do not start a second server for an open chat."
            )
    try:
        async with connected(args.endpoint, bearer) as (server, _):
            await server.require_loaded(args.thread)
    except (OSError, WebSocketException) as exc:
        raise BridgeError(
            "Cannot reach or authenticate to the selected Codex server. Thread location unverified."
        ) from exc
    if args.command == "check":
        selector = (
            f"--unix-socket {args.unix_socket}"
            if args.unix_socket
            else f"--port {args.port}"
        )
        origin = f" (launching PID {pid})" if pid else ""
        print(
            f"Thread {args.thread} is loaded on the selected Codex server{origin}. "
            f"No attachment or Discord connection made. Use {selector}"
        )
    return bearer


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    a = parse(argv)
    bearer = None
    if a.command in ("check", "run"):
        bearer = asyncio.run(check_thread(a))
        if a.command == "check":
            return 0
        # Forward a pinned endpoint: the manager has its own process ancestry.
        if a.unix_socket:
            argv.extend(["--unix-socket", str(a.unix_socket)])
        else:
            argv.extend(["--port", str(a.port)])
    state = directory()
    check_project(a, state)
    if a.command in ("serve", "local"):
        return local_command(a, state)
    payload = {"argv": argv}
    remember = False
    if a.command in ("run", "probe"):
        # The manager may be running in a different working directory.
        argv.extend(["--project", str(a.project)])
        credential = a.token_file or state / f"bot-{a.bot}.key"
        remember = getattr(a, "remember", False) and not credential.exists()
        # The manager reads saved tokens itself. Never relay those via IPC.
        payload["token"] = None
        if remember:
            payload["token"] = prompt()
    message = asyncio.run(invoke(a, state, payload, bearer=bearer))
    print(message, flush=True)
    if remember:
        save_bot_token(credential, payload["token"])
        print("Verified bot token saved for this OS user. Future launches reuse it.")
    return 0


def cli():
    try:
        return main()
    except KeyboardInterrupt:
        sys.exit(130)
    except BridgeError as exc:
        sys.exit(str(exc))
    except sqlite3.Error:
        sys.exit(
            "Cannot open the bridge database. Check free space and write access to .codex-discord-bridge."
        )
    except Exception as exc:  # noqa: BLE001 - never log raw exceptions containing credentials
        sys.exit(
            f"Stopped ({type(exc).__name__}). Check credentials, permissions and the local session."
        )


if __name__ == "__main__":
    sys.exit(cli())
