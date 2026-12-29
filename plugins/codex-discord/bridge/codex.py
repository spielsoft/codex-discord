"""Single-reader Codex app-server client. Never open a second thread on failure."""

import asyncio
import json
import os
import re
import stat
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from websockets.asyncio.client import connect

CLIENT_VERSION = "0.10.3"


class BridgeError(Exception):
    """Safe to display. Do not put raw server messages or paths in these errors."""


class InputRejected(BridgeError):
    """The server rejected this input before accepting it for a turn."""


def _protected_daemon_socket(path, tmp):
    # Codex masks this subtree with bubblewrap on Linux and Seatbelt on macOS.
    # A general /tmp grant doesn't expose it. Never trust the name alone.
    if sys.platform not in ("darwin", "linux") or not re.fullmatch(
        r"[0-9a-f]{64}", path.name
    ):
        return False
    uid = os.geteuid()
    if path.parent != tmp / f"codex-daemon-{uid}":
        return False
    try:
        directory = path.parent.lstat()
        node = path.lstat()
    except OSError:
        return False
    return (
        directory.st_uid == node.st_uid == uid
        and stat.S_ISDIR(directory.st_mode)
        and stat.S_IMODE(directory.st_mode) == 0o700
        and stat.S_ISSOCK(node.st_mode)
        and stat.S_IMODE(node.st_mode) == 0o600
    )


def verify_settings(settings, project, socket_path=None):
    policy = settings.get("sandboxPolicy") or settings.get("sandbox") or {}
    if Path(settings["cwd"]).resolve() != project.resolve():
        raise BridgeError(
            "The shared project changed. Recheck the route before reconnecting."
        )
    if settings.get("approvalPolicy") in (None, "never") or policy.get("type") not in (
        "readOnly",
        "workspaceWrite",
    ):
        raise BridgeError("Use a sandboxed session with approvals enabled.")
    if policy.get("networkAccess", False) is not False:
        raise BridgeError("Use a sandbox with network access disabled.")
    if policy["type"] == "workspaceWrite":
        protected = [
            Path.home() / ".codex-discord",
            Path.home() / ".codex-discord-bridge",
        ]
        protected = [path.resolve() for path in protected]
        tmp = Path("/tmp").resolve() if os.name != "nt" else None
        socket_dir = socket_path.parent.resolve() if socket_path else None
        roots = [project, *(Path(root) for root in policy.get("writableRoots", []))]
        if tmp and not policy.get("excludeSlashTmp"):
            roots.append(tmp)
        if os.environ.get("TMPDIR") and not policy.get("excludeTmpdirEnvVar"):
            roots.append(Path(os.environ["TMPDIR"]))
        for root in roots:
            resolved = root.resolve()
            paths = protected
            if socket_dir and not (
                resolved == tmp and _protected_daemon_socket(socket_path, tmp)
            ):
                paths = [*protected, socket_dir]
            if not root.is_absolute() or any(
                path.is_relative_to(resolved) or resolved.is_relative_to(path)
                for path in paths
            ):
                raise BridgeError(
                    "Sandbox writes overlap private bridge storage or the socket directory."
                )


def socket(endpoint, bearer):
    options = {
        "max_size": 32 << 20,
        "proxy": None,
        "open_timeout": 8,
        "close_timeout": 3,
    }
    if endpoint.startswith("unix://") and Path(endpoint[7:]).is_absolute():
        from websockets.asyncio.client import unix_connect

        return unix_connect(endpoint[7:], **options)
    if not re.fullmatch(r"ws://127\.0\.0\.1:[1-9][0-9]{0,4}", endpoint) or not bearer:
        raise BridgeError(
            "Use an authenticated IPv4 loopback socket or an absolute Unix socket."
        )
    return connect(
        endpoint,
        host="127.0.0.1",
        port=int(endpoint.rsplit(":", 1)[1]),
        additional_headers={"Authorization": "Bearer " + bearer},
        **options,
    )


class Codex:
    def __init__(self, ws, socket_path=None):
        self.ws = ws
        self.socket_path = socket_path
        self.scope = None
        self.on_failure = None
        self.sequence = 0
        self.pending = {}
        self.events = asyncio.Queue(maxsize=256)

    async def read(self):
        try:
            async for data in self.ws:
                packet = json.loads(data)
                if "method" in packet:
                    method = packet["method"]
                    if self.scope:
                        thread, project = self.scope
                        params = packet.get("params") or {}
                        if params.get("threadId") != thread:
                            continue
                        # Do not let Discord's paused queue delay a safety stop.
                        if method == "thread/settings/updated":
                            verify_settings(
                                params["threadSettings"], project, self.socket_path
                            )
                            continue
                        if method == "item/completed":
                            item = params["item"]
                            if item["type"] not in ("userMessage", "agentMessage"):
                                continue
                    if "id" in packet or method in (
                        "item/completed",
                        "turn/started",
                        "turn/completed",
                        "serverRequest/resolved",
                        "thread/closed",
                        "thread/archived",
                        "thread/settings/updated",
                    ):
                        self.events.put_nowait(packet)
                else:
                    future = self.pending.get(packet.get("id"))
                    if future and not future.done():
                        future.set_result(packet)
            raise BridgeError("Codex disconnected. Reattach manually.")
        except Exception as exc:
            # Wakeups from asyncio.wait run later. Revoke input and button
            # callbacks before another ready task can submit work.
            if self.on_failure:
                self.on_failure(exc)
            raise
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(
                        BridgeError("Codex disconnected. Check the local session.")
                    )

    async def call(self, method, **params):
        self.sequence += 1
        key = self.sequence
        self.pending[key] = future = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(20):
                await self.ws.send(
                    json.dumps({"id": key, "method": method, "params": params})
                )
                packet = await future
        finally:
            del self.pending[key]
        if "error" in packet:
            error = packet["error"]
            # Invalid request/params include a stale expectedTurnId. An internal
            # error, disconnect or timeout does not establish non-delivery.
            if method in ("turn/start", "turn/steer") and error.get("code") in (
                -32600,
                -32602,
            ):
                raise InputRejected(
                    "Message not submitted. Check the current turn, then resend."
                )
            if method == "thread/resume" and "no rollout found" in error.get(
                "message", ""
            ):
                raise BridgeError(
                    "Send the first message in the local Codex session before sharing."
                )
            raise BridgeError(f"Codex rejected {method}. Check the local session.")
        return packet["result"]

    async def initialize(self):
        await self.call(
            "initialize",
            clientInfo={"name": "codex_discord_bridge", "version": CLIENT_VERSION},
            capabilities={"experimentalApi": True, "requiredHumanApproval": True},
        )
        await self.ws.send(json.dumps({"method": "initialized"}))

    async def require_loaded(self, thread):
        """Check only in-memory thread IDs; never load, read or resume a chat."""
        cursor = None
        while True:
            page = await self.call("thread/loaded/list", cursor=cursor)
            if thread in page["data"]:
                return
            cursor = page.get("nextCursor")
            if not cursor:
                raise BridgeError(
                    "Thread not loaded on this Codex server. Check the endpoint. "
                    "A saved chat or a successful queue command is not a live connection."
                )

    async def attach(self, thread, project):
        await self.require_loaded(thread)
        self.scope = (thread, project)

        def verify(info):
            if info["id"] != thread or Path(info["cwd"]).resolve() != project.resolve():
                raise BridgeError("Wrong thread or project. Bridge stopped.")

        verify(
            (await self.call("thread/read", threadId=thread, includeTurns=False))[
                "thread"
            ]
        )
        result = await self.call(
            "thread/resume",
            threadId=thread,
            excludeTurns=True,
            initialTurnsPage={"limit": 1, "itemsView": "summary"},
        )
        info = result["thread"]
        verify(info)
        verify_settings(result, project, self.socket_path)
        # Ignore historical turns. Pending server requests are replayed separately.
        turns = (result.get("initialTurnsPage") or {}).get(
            "data", info.get("turns", [])
        )
        active = next((t["id"] for t in turns if t["status"] == "inProgress"), None)
        if not active and info["status"]["type"] == "active":
            raise BridgeError(
                "Cannot identify the active turn. Check the local session."
            )
        return active

    async def answer(self, request, decision):
        if decision not in ("accept", "decline", "cancel"):
            raise BridgeError("Only one-time decisions are supported.")
        await self.ws.send(
            json.dumps({"id": request, "result": {"decision": decision}})
        )


@asynccontextmanager
async def connected(endpoint, bearer=None):
    async with socket(endpoint, bearer) as ws:
        client = Codex(
            ws, Path(endpoint[7:]) if endpoint.startswith("unix://") else None
        )
        reader = asyncio.create_task(client.read())
        try:
            await client.initialize()
            yield client, reader
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
