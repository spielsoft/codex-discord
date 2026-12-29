"""Exercise the real client and relay against disposable local peers."""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import psutil
from bridge.codex import BridgeError, Codex, connected
from bridge.runtime import probe
from websockets.asyncio.server import serve

from bridge import relay


class Listener(unittest.TestCase):
    def test_owned_listener_needs_no_banner(self):
        child = Mock(pid=12, stderr=None)
        child.poll.return_value = None
        listener = SimpleNamespace(
            status=psutil.CONN_LISTEN, laddr=("127.0.0.1", 21001)
        )
        with patch.object(psutil, "Process") as proc:
            proc.return_value.net_connections.return_value = []
            server = Mock()
            server.net_connections.return_value = [listener]
            proc.return_value.children.return_value = [server]
            relay.wait_for_listener(child, 21001)
            proc.assert_called_with(child.pid)
            server.net_connections.assert_called_with(kind="tcp4")

    def test_other_listener_never_receives_a_capability(self):
        with (
            patch.object(relay, "child_process") as launch,
            patch.object(relay, "directory", return_value=Path.cwd()),
            patch.object(psutil, "Process") as proc,
            patch.object(relay, "store") as save,
            patch.object(relay, "connect") as connect,
            patch.object(relay.time, "monotonic", side_effect=[0, 0, 21]),
        ):
            child = launch.return_value.__enter__.return_value
            child.poll.return_value = None
            proc.return_value.net_connections.return_value = []
            proc.return_value.children.return_value = []
            with (
                self.assertRaisesRegex(BridgeError, "listener"),
                relay.loopback(["codex"]),
            ):
                self.fail("Unverified listener accepted")
            save.assert_not_called()
            connect.assert_not_called()


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_unrelated_events_do_not_fill_a_paused_route(self):
        class Socket:
            async def __aiter__(self):
                for thread, kind in (
                    ("other", "userMessage"),
                    ("target", "commandExecution"),
                ):
                    packet = json.dumps(
                        {
                            "method": "item/completed",
                            "params": {"threadId": thread, "item": {"type": kind}},
                        }
                    )
                    for _ in range(257):
                        yield packet
                yield json.dumps(
                    {"method": "turn/started", "params": {"threadId": "target"}}
                )

        client = Codex(Socket())
        client.scope = ("target", Path.cwd())
        with self.assertRaisesRegex(BridgeError, "disconnected"):
            await client.read()
        self.assertEqual(client.events.qsize(), 1)
        self.assertEqual(client.events.get_nowait()["method"], "turn/started")

    async def endpoint(self, handler):
        server = await self.enterAsyncContext(serve(handler, "127.0.0.1", 0))
        return f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"

    async def test_attach_checks_loaded_pages_and_receives_events_during_resume(self):
        project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        thread = {"id": "target", "cwd": str(project), "status": {"type": "active"}}
        resume = {
            "thread": thread,
            "cwd": str(project),
            "sandbox": {"type": "readOnly"},
            "approvalPolicy": "on-request",
            "initialTurnsPage": {"data": [{"id": "turn", "status": "inProgress"}]},
        }
        replies = [
            {},
            {"data": ["other"], "nextCursor": "second"},
            {"data": ["target"]},
            {"thread": thread},
            resume,
        ]
        requests = []
        event = {"method": "turn/started", "params": {"threadId": "target"}}

        async def server(ws):
            self.assertEqual(ws.request.headers["Authorization"], "Bearer fixture")
            async for frame in ws:
                packet = json.loads(frame)
                requests.append(packet)
                if packet["method"] == "thread/resume":
                    await ws.send(json.dumps(event))
                if "id" in packet:
                    await ws.send(
                        json.dumps({"id": packet["id"], "result": replies.pop(0)})
                    )

        endpoint = await self.endpoint(server)
        async with asyncio.timeout(5), connected(endpoint, "fixture") as (client, _):
            self.assertEqual(await client.attach("target", project), "turn")
            self.assertEqual(await client.events.get(), event)
        self.assertEqual(
            [r["method"] for r in requests],
            [
                "initialize",
                "initialized",
                "thread/loaded/list",
                "thread/loaded/list",
                "thread/read",
                "thread/resume",
            ],
        )
        self.assertEqual(requests[3]["params"]["cursor"], "second")
        self.assertEqual(
            requests[4]["params"], {"threadId": "target", "includeTurns": False}
        )
        self.assertEqual(requests[5]["params"]["threadId"], "target")
        self.assertTrue(requests[5]["params"]["excludeTurns"])

    async def test_relay_round_trip_over_stdio_pipes(self):
        async def echo(ws):
            async for frame in ws:
                await ws.send(frame)

        endpoint = await self.endpoint(echo)
        script = """
import sys
from bridge.relay import forward
from websockets.sync.client import connect
with connect(sys.argv[1], proxy=None) as ws:
    forward(ws)
"""
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-c",
            script,
            endpoint,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(10):
                data = '{"text":"π"}'.encode()
                child.stdin.write(b"\n" + data + b"\r\n")
                await child.stdin.drain()
                self.assertEqual(await child.stdout.readline(), data + b"\n")
                child.stdin.close()
                self.assertEqual(await child.wait(), 0)
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()

    async def test_probe_matches_own_gateway_receipt_even_before_send_returns(self):
        gateway = SimpleNamespace(user=SimpleNamespace(id=1), wait_for=AsyncMock())
        target = SimpleNamespace(id=2)

        async def send(text):
            check = gateway.wait_for.await_args.kwargs["check"]
            for message_id in (3, 4):
                check(
                    SimpleNamespace(channel=target, author=gateway.user, id=message_id)
                )
            return SimpleNamespace(id=4)

        target.send = send
        bot = SimpleNamespace(gateway=gateway, target=target, failed=asyncio.Event())
        async with asyncio.timeout(3):
            self.assertEqual(await probe(bot), 4)
