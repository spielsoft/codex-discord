"""Local manager IPC with temporary state and no external services."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from bridge.__main__ import dispatch, invoke, parse
from bridge.codex import BridgeError
from bridge.control import Control, election, request, sign
from bridge.storage import store


class ControlChannel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.record = Path(self.enterContext(tempfile.TemporaryDirectory())) / "manager"
        self.dispatch = AsyncMock(return_value="ready")
        self.control = Control(self.dispatch)
        await self.control.listen(self.record)
        self.info = json.loads(self.record.read_text())

    async def test_stale_record_after_listener_closes(self):
        await self.control.close()
        with self.assertRaisesRegex(BridgeError, "Retry status"):
            await request(self.record, {"argv": ["status"]})

    async def test_round_trip_and_wrong_manager_key(self):
        self.addAsyncCleanup(self.control.close)
        payload = {"argv": ["status"]}
        self.assertEqual(
            await request(self.record, payload), f"ready (manager PID {os.getpid()})"
        )
        wrong = self.record.with_suffix(".wrong")
        store(wrong, json.dumps({**self.info, "key": "00" * 32}))
        with self.assertRaisesRegex(BridgeError, "Cannot verify"):
            await request(wrong, payload)
        self.dispatch.assert_awaited_once_with(payload)

    async def test_client_proof_cannot_be_reused(self):
        self.addAsyncCleanup(self.control.close)
        data = b'{"argv":["status"]}\n'
        proof = None
        async with asyncio.timeout(5):
            for attempt in range(2):
                reader, writer = await asyncio.open_connection(
                    "127.0.0.1", self.info["port"]
                )
                try:
                    writer.write(bytes(32))
                    challenge = (await reader.readexactly(64))[:32]
                    if not attempt:
                        proof = sign(self.control.key, b"client" + challenge + data)
                    writer.write(proof + data)
                    response = await reader.readline()
                    if not attempt:
                        self.assertEqual(json.loads(response), {"message": "ready"})
                    else:
                        self.assertEqual(response, b"")
                finally:
                    writer.close()
                    await writer.wait_closed()
        self.dispatch.assert_awaited_once_with(json.loads(data))


class Manager(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = state / "project"
        project.mkdir()
        self.args = [
            "--port",
            "51234",
            "--project",
            str(project),
            "--bot",
            "1",
            "--guild",
            "2",
            "--channel",
            "3",
        ]
        self.hub = SimpleNamespace(
            state=state,
            endpoint="ws://127.0.0.1:51234",
            links={1: SimpleNamespace(token="shared")},
            routes={},
            probe=AsyncMock(return_value="verified"),
        )

    async def test_probe_requires_opt_in_for_active_bot_and_prefers_saved_key(self):
        payload = {"argv": ["probe", *self.args]}
        self.assertIsNone(await dispatch(self.hub, payload))
        self.hub.probe.assert_not_awaited()
        payload["argv"].append("--share-bot")
        self.assertEqual(await dispatch(self.hub, payload), "verified")
        self.assertEqual(self.hub.probe.await_args.args[1], "shared")
        store(self.hub.state / "bot-1.key", "fixture")
        await dispatch(self.hub, payload)
        self.assertEqual(self.hub.probe.await_args.args[1], "fixture")
        await dispatch(self.hub, {**payload, "token": "provided"})
        self.assertEqual(self.hub.probe.await_args.args[1], "provided")

    async def test_probe_and_prompt_never_hold_election(self):
        def available():
            with election(self.hub.state, self.hub.endpoint) as (_, owner):
                self.assertTrue(owner)
            return "fixture"

        async def probing(*args):
            available()
            return "verified"

        args = parse(["probe", *self.args])
        with (
            patch("bridge.__main__.prompt", side_effect=available),
            patch("bridge.__main__.manage", side_effect=probing),
        ):
            result = await invoke(args, self.hub.state, {"argv": []}, bearer=None)
        self.assertEqual(result, "verified")

    async def test_existing_caller_stops_last_route_and_manager_exits(self):
        hub = self.hub
        hub.last_error = None
        started = asyncio.Event()
        hub.idle = asyncio.Event()
        hub.close = AsyncMock()
        tid = str(uuid4())

        async def attach(args, token):
            self.assertEqual(token, "fixture")
            hub.routes[args.thread] = args.channel
            started.set()
            return "live"

        async def stop(thread):
            del hub.routes[thread]
            hub.idle.set()
            return "stopped"

        hub.attach, hub.stop = attach, stop
        store(hub.state / "bot-1.key", "fixture")

        async def run(*argv):
            return await invoke(parse(argv), hub.state, {"argv": argv}, bearer=None)

        with patch("bridge.__main__.Hub", return_value=hub):
            async with asyncio.timeout(5), asyncio.TaskGroup() as group:
                manager = group.create_task(
                    run("run", *self.args, "--user", "4", "--thread", tid)
                )
                await started.wait()
                result = await run("stop", "--port", "51234", "--thread", tid)
                self.assertIn("Existing bridge: stopped", result)
        self.assertIn("Bridge stopped", manager.result())
        hub.close.assert_awaited_once()
        self.assertFalse(list(hub.state.glob("manager-*.json")))
