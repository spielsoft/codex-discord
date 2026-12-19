"""Run from the plugin directory or repository root with python -m bridge."""

import argparse
import asyncio
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from . import REPO_ROOT
from .codex import BridgeError
from .discord_io import Gateway
from .runtime import service
from .storage import directory, prompt, read, reserve, store

LOCAL_ENV = "CODEX_BRIDGE_LOCAL_BEARER"


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "local", "probe", "run"):
        sub = commands.add_parser(name)
        if name in ("local", "serve", "run"):
            sub.add_argument("--port", type=int, default=46137)
        if name in ("local", "run"):
            sub.add_argument("--thread", type=uuid.UUID, required=name == "run")
        if name != "serve":
            sub.add_argument("--project", type=Path, required=True)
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
            sub.add_argument(
                "--approvals",
                action="store_true",
                help="Allow owner-only one-time command decisions",
            )
            sub.add_argument(
                "--unix-socket",
                type=Path,
                help="Attach to an existing private Unix socket",
            )
    a = parser.parse_args(argv)
    if getattr(a, "thread", None):
        a.thread = str(a.thread)
    if hasattr(a, "port"):
        if not 1024 <= a.port <= 65535:
            parser.error("Choose an unprivileged TCP port.")
        a.endpoint = f"ws://127.0.0.1:{a.port}"
    if getattr(a, "unix_socket", None):
        if (
            os.name == "nt"
            or not a.unix_socket.is_absolute()
            or not a.unix_socket.is_socket()
        ):
            parser.error("Choose an existing absolute Unix socket.")
        a.endpoint = "unix://" + str(a.unix_socket)
    if hasattr(a, "project"):
        a.project = a.project.resolve(strict=True)
        if not a.project.is_dir():
            parser.error("Choose a project directory.")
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


def local_command(a, state):
    exe = shutil.which("codex")
    if not exe:
        raise BridgeError("Codex CLI was not found on PATH.")
    path = state / f"server-{a.port}.key"
    if a.command == "serve":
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
    token = read(path)
    if not token:
        raise BridgeError("Start the local bridge server first.")
    if a.command == "local":
        command = [exe, "--remote", a.endpoint, "--remote-auth-token-env", LOCAL_ENV]
        if a.thread:
            command.extend(["resume", a.thread])
        return subprocess.call(
            command, env={**os.environ, LOCAL_ENV: token}, cwd=a.project
        )
    return token


def main(argv=None):
    a = parse(argv)
    state = directory()
    if hasattr(a, "project") and state.resolve().is_relative_to(a.project):
        raise BridgeError(
            "Use a project that does not contain the bridge's private state."
        )
    if a.command in ("serve", "local"):
        return local_command(a, state)
    credential = a.token_file or state / f"bot-{a.bot}.key"
    bearer = (
        local_command(a, state) if a.command == "run" and not a.unix_socket else None
    )
    with reserve(
        state, a.bot, a.channel, getattr(a, "thread", None), share_bot=a.share_bot
    ):
        token = read(credential)
        if not token and (a.token_file or token is not None):
            raise BridgeError("The specified token file is missing or empty.")
        remember = getattr(a, "remember", False) and token is None
        token = token or prompt()
        bot = Gateway(a.bot, a.guild, a.channel, state=state)
        asyncio.run(service(bot, token, a, state / "messages.sqlite3", bearer))
        if remember:
            store(credential, token)
            print(
                "Verified bot token saved for this OS user. Future launches reuse it."
            )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except BridgeError as exc:
        sys.exit(str(exc))
    except Exception as exc:  # noqa: BLE001 - never log raw exceptions containing credentials
        sys.exit(
            f"Stopped ({type(exc).__name__}). Check credentials, permissions and the local session."
        )
