"""Optional live protocol test. Disposable authenticated loopback, fake model, no Discord."""

import asyncio
import hashlib
import json
import os
import secrets
import socket
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bridge.codex import BridgeError, connected
from bridge.discord_io import Gateway
from bridge.runtime import pump, run_route
from bridge.session import Route, Session


class Output:
    def __init__(self):
        self.answers = asyncio.Queue()
        self.cards = asyncio.Queue()
        self.resolved = asyncio.Queue()

    async def say(self, text):
        await self.answers.put(text)

    async def card(self, text, decide, deny):
        card = SimpleNamespace(
            text=text, decide=decide, sent=False, close=self.resolved.put, deny=deny
        )
        await self.cards.put(card)
        return card


@unittest.skipUnless(
    os.environ.get("BRIDGE_TEST_CODEX"),
    "set BRIDGE_TEST_CODEX to the absolute executable",
)
class LiveServer(unittest.IsolatedAsyncioTestCase):
    async def respond(self, r, w):
        header = await r.readuntil(b"\r\n\r\n")
        length = next(
            (
                int(l.split(b":")[1])
                for l in header.lower().splitlines()
                if l.startswith(b"content-length:")
            ),
            0,
        )
        await r.readexactly(length)
        if b"/responses " not in header.splitlines()[0]:
            w.write(
                b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
        else:
            self.count += 1
            n = self.count
            item = {
                "type": "function_call",
                "name": "exec_command",
                "call_id": f"call_{n}",
                "arguments": json.dumps(
                    {
                        "cmd": "echo fixture",
                        "login": False,
                        "sandbox_permissions": "require_escalated",
                        "justification": "Offline approval fixture",
                    }
                ),
            }
            if n % 2 == 0:
                item = {
                    "type": "message",
                    "id": f"msg_{n}",
                    "role": "assistant",
                    "phase": "final_answer",
                    "content": [{"type": "output_text", "text": f"answer-{n}"}],
                }
            events = [
                {
                    "type": "response.created",
                    "response": {"id": f"r{n}", "status": "in_progress"},
                },
                {"type": "response.output_item.done", "output_index": 0, "item": item},
                {
                    "type": "response.completed",
                    "response": {
                        "id": f"r{n}",
                        "status": "completed",
                        "output": [item],
                    },
                },
            ]
            body = "".join(
                "event: " + e["type"] + "\ndata: " + json.dumps(e) + "\n\n"
                for e in events
            ).encode()
            w.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\nContent-Length: "
                + str(len(body)).encode()
                + b"\r\n\r\n"
                + body
            )
        await w.drain()
        w.close()

    async def asyncSetUp(self):
        self.count = 0
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        fake = await asyncio.start_server(self.respond, "127.0.0.1", 0)
        self.addCleanup(fake.close)
        base = "http://127.0.0.1:" + str(fake.sockets[0].getsockname()[1]) + "/v1"
        self.token = secrets.token_urlsafe(32)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.endpoint = "ws://127.0.0.1:" + str(s.getsockname()[1])
        args = [
            os.environ["BRIDGE_TEST_CODEX"],
            "app-server",
            "--listen",
            self.endpoint,
            "--ws-auth",
            "capability-token",
            "--ws-token-sha256",
            hashlib.sha256(self.token.encode()).hexdigest(),
        ]
        for k, v in {
            "model": "gpt-5.4",
            "model_provider": "fixture",
            "model_providers.fixture.name": "Fixture",
            "model_providers.fixture.base_url": base,
            "model_providers.fixture.wire_api": "responses",
            "model_providers.fixture.request_max_retries": 0,
            "model_providers.fixture.stream_max_retries": 0,
            "features.shell_snapshot": False,
            "analytics.enabled": False,
            "cli_auth_credentials_store": "file",
            "approval_policy": "on-request",
            "sandbox_mode": "read-only",
        }.items():
            args.extend(["-c", k + "=" + json.dumps(v)])
        env = {
            k: os.environ[k]
            for k in ("PATH", "SystemRoot", "COMSPEC", "SHELL")
            if k in os.environ
        }
        env.update(
            CODEX_HOME=str(self.project),
            TMPDIR=str(self.project),
            TEMP=str(self.project),
            TMP=str(self.project),
        )
        child = await asyncio.create_subprocess_exec(
            *args, cwd=self.project, env=env, stdout=asyncio.subprocess.DEVNULL
        )

        async def stop():
            if child.returncode is None:
                child.terminate()
                try:
                    await asyncio.wait_for(child.wait(), 4)
                except TimeoutError:
                    child.kill()
                    await child.wait()

        self.addAsyncCleanup(stop)
        for _ in range(80):
            if child.returncode is not None:
                self.fail("App server stopped")
            try:
                self.local, _ = await self.enterAsyncContext(
                    connected(self.endpoint, self.token)
                )
                break
            except ConnectionRefusedError:
                await asyncio.sleep(0.1)
        else:
            self.fail("No listener")

    async def next_request(self):
        while True:
            event = await self.local.events.get()
            if "id" in event:
                return event

    async def test_gateway_through_server(self):
        # Only Discord network I/O is stubbed. Use the actual button callback,
        # message dispatcher, shared socket, approval resolution and final delivery.
        async with asyncio.timeout(15):
            info = await self.local.call(
                "thread/start", cwd=str(self.project), approvalPolicy="on-request"
            )
            tid = info["thread"]["id"]
            self.count = -1
            await self.local.call(
                "turn/start",
                threadId=tid,
                input=[{"type": "text", "text": "pre-bridge history"}],
            )
            while (await self.local.events.get())["method"] != "turn/completed":
                pass
            route = Route(1, 2, 3, tid, self.project, True)
            gateway = Gateway(4, 1, 2)
            sent = asyncio.Queue()
            edited = asyncio.Queue()

            async def send(text, **kwargs):
                msg = SimpleNamespace(
                    id=999,
                    edit=AsyncMock(side_effect=lambda **kw: edited.put_nowait(kw)),
                )
                await sent.put((text, kwargs.get("view"), msg))
                return msg

            gateway.target = SimpleNamespace(send=send)
            task = asyncio.create_task(
                run_route(gateway, route, self.endpoint, self.token, ":memory:")
            )
            try:
                while gateway.inbox is None:
                    if task.done():
                        task.result()
                    await asyncio.sleep(0.01)
                user = SimpleNamespace(id=3, bot=False)
                incoming = SimpleNamespace(
                    guild=SimpleNamespace(id=1),
                    channel=SimpleNamespace(id=2),
                    author=user,
                    webhook_id=None,
                    attachments=[],
                    is_system=lambda: False,
                    id=723,
                    content="Gateway input",
                )
                await gateway.on_message(incoming)
                await gateway.on_message(incoming)
                text, view, msg = await sent.get()
                self.assertIn("echo fixture", text)
                request = await self.next_request()
                self.assertEqual(request["params"]["threadId"], tid)
                interaction = SimpleNamespace(
                    user=user,
                    guild_id=1,
                    channel_id=2,
                    message=msg,
                    response=AsyncMock(),
                    followup=AsyncMock(),
                )
                await view.decline.callback(interaction)
                self.assertIsNone((await edited.get())["view"])
                self.assertTrue(view.closed)
                result = await sent.get()
                self.assertIn(
                    result[0],
                    ["answer-2", "Turn interrupted."],
                )
                self.assertIsNone(result[1])
                self.assertTrue(sent.empty())
                self.count = 2
                await self.local.call(
                    "turn/start",
                    threadId=tid,
                    input=[{"type": "text", "text": "local"}],
                )
                self.assertEqual((await sent.get())[0], "**Local user**\nlocal")
                _, view, msg = await sent.get()
                request = await self.next_request()
                await self.local.answer(request["id"], "decline")
                self.assertIsNone((await edited.get())["view"])
                self.assertTrue(view.closed)
                self.assertEqual((await sent.get())[0], "answer-4")
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await gateway.close()

    async def test_shared_turn_and_approval(self):
        async with asyncio.timeout(28):
            info = await self.local.call(
                "thread/start", cwd=str(self.project), approvalPolicy="on-request"
            )
            tid = info["thread"]["id"]
            await self.local.call(
                "turn/start", threadId=tid, input=[{"type": "text", "text": "local"}]
            )
            ask = await self.next_request()
            self.assertEqual(ask["method"], "item/commandExecution/requestApproval")
            second, reader = await self.enterAsyncContext(
                connected(self.endpoint, self.token)
            )
            with self.assertRaises(BridgeError):
                await second.attach(tid, self.project.parent)
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            out = Output()
            session = Session(Route(1, 2, 3, tid, self.project, True), second, out, db)
            session.active = await second.attach(tid, self.project)
            self.assertEqual(session.active, ask["params"]["turnId"])

            async def get(queue):
                future = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(
                    [future, task, reader],
                    timeout=7,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if future not in done:
                    future.cancel()
                    for t in done:
                        t.result()
                    self.fail(
                        f"Missing event: cards={len(session.cards)} answers={out.answers.qsize()} model calls={self.count}"
                    )
                return future.result()

            task = asyncio.create_task(pump(session))
            try:
                card = await get(out.cards)
                self.assertIsNotNone(card.decide, ask["params"])
                self.assertTrue(await card.decide(card, card.deny))
                self.assertEqual(await get(out.resolved), "Resolved in Codex")
                self.assertIn(
                    await get(out.answers),
                    ["answer-2", "Turn interrupted."],
                )
                self.count = 2
                self.assertFalse(await card.decide(card, "accept"))
                await second.events.put(
                    SimpleNamespace(
                        guild=SimpleNamespace(id=1),
                        channel=SimpleNamespace(id=2),
                        author=SimpleNamespace(id=3, bot=False),
                        webhook_id=None,
                        attachments=[],
                        is_system=lambda: False,
                        id=789,
                        content="Discord fixture",
                    )
                )
                request = await self.next_request()
                self.assertEqual(request["params"]["threadId"], tid)
                await get(out.cards)
                await self.local.answer(request["id"], "decline")
                await get(out.resolved)
                self.assertEqual(await get(out.answers), "answer-4")
                await self.local.call(
                    "turn/start",
                    threadId=tid,
                    input=[{"type": "text", "text": "local again"}],
                )
                self.assertEqual(await get(out.answers), "**Local user**\nlocal again")
                third = await self.next_request()
                await self.local.answer(third["id"], "decline")
                self.assertEqual(await get(out.answers), "answer-6")
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
