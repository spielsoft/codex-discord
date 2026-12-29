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
from websockets.exceptions import ConnectionClosed

from .decisions import FILES, LEGACY, REQUESTS, thread_id

CLIENT_VERSION = "0.11.0"


class BridgeError(Exception):
    """Safe to display. Do not put raw server messages or paths in these errors."""


class CodexDisconnected(BridgeError):
    """The socket closed. Only a fresh authenticated attachment can restore it."""


class InputRejected(BridgeError):
    """The server rejected this input before accepting it for a turn."""


def _macos_daemon_socket(path, tmp):
    # Codex's Seatbelt policy denies access to this exact per-user subtree
    # after granting /tmp. Never infer that protection from a name alone.
    if sys.platform != "darwin" or not re.fullmatch(r"[0-9a-f]{64}", path.name):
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
                resolved == tmp and _macos_daemon_socket(socket_path, tmp)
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
        self.sequence = 0
        self.pending = {}
        self.events = asyncio.Queue(maxsize=256)
        self.requests = {}
        self.patches = {}

    def track(self, packet):
        """Invalidate controls at socket receipt, even if Discord delivery is paused."""
        if not self.scope or thread_id(packet) != self.scope[0]:
            return
        method = packet["method"]
        p = packet["params"]
        turn = p.get("turnId")
        if method in REQUESTS and "id" in packet:
            if self.requests.get(packet["id"]) != packet:
                self.requests[packet["id"]] = packet
        elif method == "serverRequest/resolved":
            self.requests.pop(p["requestId"], None)
        elif method in ("thread/closed", "thread/archived"):
            self.requests.clear()
            self.patches.clear()
        elif method == "turn/completed":
            ended = p["turn"]["id"]
            for key, request in list(self.requests.items()):
                if (
                    request["params"].get("turnId") == ended
                    or request["method"] in LEGACY
                ):
                    del self.requests[key]
            self.patches = {k: v for k, v in self.patches.items() if k[0] != ended}
        elif method == "item/fileChange/patchUpdated":
            self.patches[turn, p["itemId"]] = p["changes"]
        elif method == "item/started" and p["item"]["type"] == "fileChange":
            self.patches[turn, p["item"]["id"]] = p["item"]["changes"]

    def current(self, packet, changes):
        if self.requests.get(packet["id"]) is not packet:
            return False
        p = packet["params"]
        return (
            packet["method"] != FILES
            or self.patches.get((p.get("turnId"), p.get("itemId"))) == changes
        )

    async def patch_for(self, packet):
        p = packet["params"]
        key = p.get("turnId"), p.get("itemId")
        if not all(key):
            return None
        if key not in self.patches:
            # Reattached clients may have missed item/started. Read just this
            # item. A concurrently delivered patchUpdated takes precedence.
            try:
                result = await self.call(
                    "thread/items/read",
                    threadId=p["threadId"],
                    turnId=key[0],
                    itemIds=[key[1]],
                )
            except (BridgeError, TimeoutError):
                return self.patches.get(key)
            for row in result.get("data", []):
                if row.get("turnId") != key[0] or row.get("outputDeferred"):
                    continue
                item = row.get("item", {})
                if (
                    item.get("id") == key[1]
                    and item.get("type") == "fileChange"
                    and self.requests.get(packet["id"]) is packet
                ):
                    self.patches.setdefault(key, item.get("changes"))
        return self.patches.get(key)

    async def read(self):
        try:
            async for data in self.ws:
                packet = json.loads(data)
                if "method" in packet:
                    method = packet["method"]
                    self.track(packet)
                    # Do not let Discord's paused queue delay a safety stop.
                    if method == "thread/settings/updated" and self.scope:
                        thread, project = self.scope
                        params = packet["params"]
                        if params["threadId"] == thread:
                            verify_settings(
                                params["threadSettings"], project, self.socket_path
                            )
                            continue
                    if (
                        method == "item/started"
                        and packet.get("params", {}).get("item", {}).get("type")
                        != "fileChange"
                    ):
                        continue
                    if "id" in packet or method in (
                        "item/started",
                        "item/fileChange/patchUpdated",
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
        except ConnectionClosed:
            pass
        finally:
            self.requests.clear()
            self.patches.clear()
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(
                        BridgeError("Codex disconnected. Check the local session.")
                    )
        raise CodexDisconnected("Codex disconnected. Check the original endpoint.")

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
        await self.respond(request, {"decision": decision})

    async def respond(self, request, result):
        await self.ws.send(
            json.dumps({"id": request, "result": result}, allow_nan=False)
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
