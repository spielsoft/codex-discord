"""Single-reader Codex app-server client. Never open a second thread on failure."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

from websockets.asyncio.client import connect


class BridgeError(Exception):
    """Safe to display. Do not put raw server messages or paths in these errors."""


def verify_settings(settings, project):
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
    def __init__(self, ws):
        self.ws = ws
        self.sequence = 0
        self.pending = {}
        self.events = asyncio.Queue(maxsize=256)

    async def read(self):
        try:
            async for data in self.ws:
                packet = json.loads(data)
                if "method" in packet:
                    method = packet["method"]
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
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(
                        BridgeError("Codex disconnected. Check the local session.")
                    )
        raise BridgeError("Codex disconnected. Reattach manually.")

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
            if method == "thread/resume" and "no rollout found" in packet["error"].get(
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
            clientInfo={"name": "codex_discord_bridge", "version": "0.6.0"},
            capabilities={"experimentalApi": True, "requiredHumanApproval": True},
        )
        await self.ws.send(json.dumps({"method": "initialized"}))

    async def attach(self, thread, project):
        cursor = None
        while True:
            page = await self.call("thread/loaded/list", cursor=cursor)
            if thread in page["data"]:
                break
            cursor = page.get("nextCursor")
            if not cursor:
                raise BridgeError(
                    "Thread not loaded. Attach the local CLI to this server first."
                )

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
        verify_settings(result, project)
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
        client = Codex(ws)
        reader = asyncio.create_task(client.read())
        try:
            await client.initialize()
            yield client, reader
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
