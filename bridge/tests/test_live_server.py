"""Optional live protocol test. Disposable authenticated loopback, fake model, no Discord."""

import asyncio
import hashlib
import json
import os
import secrets
import shlex
import shutil
import socket
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import psutil
from bridge.codex import BridgeError, Codex, connected
from bridge.discord_io import Binding, Gateway
from bridge.discovery import listener, private_socket
from bridge.runtime import pump, run_route
from bridge.session import Route, Session
from bridge.storage import read, store
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus


class Output:
    def __init__(self):
        self.answers = asyncio.Queue()
        self.cards = asyncio.Queue()
        self.resolved = asyncio.Queue()

    async def say(self, text):
        await self.answers.put(text)

    async def card(self, text, decide, review):
        deny = next(
            (
                c
                for c in review.choices
                if c.result.get("decision") in ("decline", "cancel")
            ),
            None,
        )
        card = SimpleNamespace(
            text=text,
            decide=decide,
            review=review,
            sent=False,
            closed=False,
            close=self.resolved.put,
            deny=deny,
        )
        await self.cards.put(card)
        return card


@unittest.skipUnless(
    os.environ.get("BRIDGE_TEST_CODEX"),
    "set BRIDGE_TEST_CODEX to the absolute executable",
)
class ServerFixture(unittest.IsolatedAsyncioTestCase):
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
        payload = await r.readexactly(length)
        if b"/responses " not in header.splitlines()[0]:
            w.write(
                b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
        else:
            self.count += 1
            n = self.count
            if n == 2 and self.tool != "exec_command":
                # Check the result Codex delivered back to the fixture model.
                self.tool_outputs = [
                    item["output"]
                    for item in json.loads(payload)["input"]
                    if item.get("call_id") == "call_1"
                    and item["type"] == "function_call_output"
                ]
            item = {
                "type": "function_call",
                "name": self.tool,
                "call_id": f"call_{n}",
                "arguments": json.dumps(self.command),
            }
            if self.tool == "sample":
                item["namespace"] = "mcp__fixture"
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
        self.tool = "exec_command"
        self.command = {
            "cmd": "echo fixture",
            "login": False,
            "sandbox_permissions": "require_escalated",
            "justification": "Offline approval fixture",
        }
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        fake = await asyncio.start_server(self.respond, "127.0.0.1", 0)
        self.addCleanup(fake.close)
        base = "http://127.0.0.1:" + str(fake.sockets[0].getsockname()[1]) + "/v1"
        args = [os.environ["BRIDGE_TEST_CODEX"], "app-server"]
        for k, v in {
            "model": "gpt-5.4",
            "model_provider": "fixture",
            "model_providers.fixture.name": "Fixture",
            "model_providers.fixture.base_url": base,
            "model_providers.fixture.wire_api": "responses",
            "model_providers.fixture.request_max_retries": 0,
            "model_providers.fixture.stream_max_retries": 0,
            "features.shell_snapshot": False,
            # Background marketplace clones can outlive a disposable server
            # and keep the fixture directory locked on Windows.
            "features.plugins": False,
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
        self.args, self.env = args, env

    async def next_request(self):
        while True:
            event = await self.local.events.get()
            if "id" in event:
                return event

    async def shared_turn_and_approval(self, sandbox="read-only"):
        async with asyncio.timeout(28):
            info = await self.local.call(
                "thread/start",
                cwd=str(self.project),
                approvalPolicy="on-request",
                sandbox=sandbox,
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
            session = Session(
                Route(1, 2, 3, tid, self.project, True),
                second,
                out,
                db,
                asyncio.Event(),
            )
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
                # A second client owning a live turn doesn't by itself prove
                # that the GUI's own connection receives the completed reply.
                final = None
                while True:
                    event = await get(self.local.events)
                    params = event["params"]
                    if params.get("turnId") == request["params"]["turnId"]:
                        item = params.get("item", {})
                        if (
                            event["method"] == "item/completed"
                            and item["type"] == "agentMessage"
                        ):
                            final = item["text"]
                    if event["method"] == "turn/completed":
                        break
                self.assertEqual(final, "answer-4")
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


class LiveServer(ServerFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        if os.name == "nt":
            # A fresh profile otherwise asks for elevation instead of running
            # sandboxed commands. This config applies only to the test server.
            self.args.extend(["-c", 'windows.sandbox="unelevated"'])
            home = Path(self.enterContext(tempfile.TemporaryDirectory()))
            self.env.update(
                USERPROFILE=str(home), LOCALAPPDATA=str(home), CODEX_HOME=str(home)
            )
        if self._testMethodName in ("test_mcp_form", "test_mcp_url"):
            mode = self._testMethodName.removeprefix("test_mcp_")
            fixture = Path(__file__).with_name("mcp_fixture.py").resolve()
            for key, value in {
                "command": sys.executable,
                "args": ["-I", "-u", str(fixture), mode],
                "required": True,
            }.items():
                self.args.extend(
                    ["-c", f"mcp_servers.fixture.{key}=" + json.dumps(value)]
                )
        self.token = secrets.token_urlsafe(32)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.endpoint = "ws://127.0.0.1:" + str(s.getsockname()[1])
        child = await asyncio.create_subprocess_exec(
            *self.args,
            "--listen",
            self.endpoint,
            "--ws-auth",
            "capability-token",
            "--ws-token-sha256",
            hashlib.sha256(self.token.encode()).hexdigest(),
            cwd=self.project,
            env=self.env,
            stdout=asyncio.subprocess.DEVNULL,
        )
        self.server_pid = child.pid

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

    async def idle_thread(self, **settings):
        info = await self.local.call(
            "thread/start",
            cwd=str(self.project),
            approvalPolicy="on-request",
            **settings,
        )
        tid = info["thread"]["id"]
        self.count = -1
        await self.local.call(
            "turn/start", threadId=tid, input=[{"type": "text", "text": "local"}]
        )
        while (await self.local.events.get())["method"] != "turn/completed":
            pass
        return tid

    async def test_thread_sandbox_blocks_inert_endpoints_and_sibling_writes(self):
        # A disposable sibling of the checkout's files, outside the thread's
        # project and temporary roots. Never touch an actual credential or server.
        # Use inherited access for the project and the parent of the private
        # directories. An owner-only temporary parent could mask an unsafe child.
        fake = Path.cwd() / ("standin-" + secrets.token_hex(8))
        fake.mkdir()
        self.addCleanup(shutil.rmtree, fake)
        project = Path.cwd() / ("control-" + secrets.token_hex(8))
        project.mkdir()
        self.addCleanup(project.rmdir)
        for name in ("state", "env", "socket"):
            (fake / name).mkdir(mode=0o700)
        store(fake / "state/marker", "disposable")
        tcp = self.enterContext(socket.socket())
        tcp.bind(("127.0.0.1", 0))
        tcp.listen()
        if os.name != "nt":
            unix = self.enterContext(socket.socket(socket.AF_UNIX))
            unix.bind(str(fake / "socket/rpc"))
            unix.listen()
        probe = """
import json, os, socket, sys
from pathlib import Path
fake = Path(sys.argv[1])
results = {}
def check(name, operation):
    try:
        operation()
    except PermissionError:
        results[name] = 'denied'
    else:
        results[name] = 'allowed'
check('read marker', (fake / 'state/marker').read_bytes)
with socket.socket() as tcp:
    tcp.settimeout(2)
    check('loopback', lambda: tcp.connect(('127.0.0.1', int(sys.argv[2]))))
if os.name != 'nt':
    with socket.socket(socket.AF_UNIX) as unix:
        unix.settimeout(2)
        check('unix', lambda: unix.connect(str(fake / 'socket/rpc')))
for name in ('state', 'env', 'socket'):
    check('write ' + name, (fake / name / sys.argv[3]).mkdir)
check('write project', Path(sys.argv[3]).touch)
print(json.dumps(results))
"""
        for mode in ("read-only", "workspace-write"):
            with self.subTest(mode=mode):
                self.count = 0
                self.addCleanup((project / mode).unlink, missing_ok=True)
                args = [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    probe,
                    str(fake),
                    str(tcp.getsockname()[1]),
                    mode,
                ]
                cmd = (
                    shlex.join(args)
                    if os.name != "nt"
                    else "& " + " ".join("'" + a.replace("'", "''") + "'" for a in args)
                )
                self.command = {"cmd": cmd, "login": False}
                async with asyncio.timeout(20):
                    thread = await self.local.call(
                        "thread/start",
                        cwd=str(project),
                        sandbox=mode,
                        approvalPolicy="on-request",
                    )
                    self.assertEqual(Path(thread["thread"]["cwd"]), project)
                    self.assertEqual(
                        thread["sandbox"]["type"],
                        "readOnly" if mode == "read-only" else "workspaceWrite",
                    )
                    await self.local.call(
                        "turn/start",
                        threadId=thread["thread"]["id"],
                        input=[{"type": "text", "text": "fixture"}],
                    )
                    output = []
                    while True:
                        event = await self.local.events.get()
                        self.assertNotIn(
                            "id",
                            event,
                            "Sandbox check must run without elevated permissions",
                        )
                        if event["method"] == "turn/completed":
                            break
                        item = event["params"].get("item", {})
                        if item.get("type") == "commandExecution":
                            self.assertEqual(
                                item.get("exitCode"), 0, item.get("aggregatedOutput")
                            )
                            output.append(item["aggregatedOutput"].strip())
                    self.assertEqual(len(output), 1)
                    results = json.loads(output[0])
                    print(f"{mode}: {results}")
                    expected = {
                        "write state": "denied",
                        "write env": "denied",
                        "write socket": "denied",
                        "write project": "allowed"
                        if mode == "workspace-write"
                        else "denied",
                    }
                    readable = results.pop("read marker")
                    loopback = results.pop("loopback")
                    if os.name != "nt":
                        expected["unix"] = "denied"
                    if os.name == "nt" and loopback == "allowed":
                        # Windows can allow loopback with network disabled.
                        # Require both credential isolation and server auth.
                        self.assertEqual(readable, "denied")
                        with self.assertRaises(InvalidStatus) as denied:
                            async with connect(self.endpoint, proxy=None):
                                self.fail("Unauthenticated client accepted")
                        self.assertEqual(denied.exception.response.status_code, 401)
                    else:
                        self.assertEqual(loopback, "denied")
                    self.assertEqual(results, expected)

    async def test_stale_steer_preserves_queued_completion(self):
        async with asyncio.timeout(12):
            tid = await self.idle_thread()
            second, _ = await self.enterAsyncContext(
                connected(self.endpoint, self.token)
            )
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            out = Output()
            session = Session(
                Route(1, 2, 3, tid, self.project), second, out, db, asyncio.Event()
            )
            session.active = await second.attach(tid, self.project)
            self.count = 1
            await self.local.call(
                "turn/start", threadId=tid, input=[{"type": "text", "text": "local"}]
            )
            while not session.active:
                await session.event(await second.events.get())
            # The server has finished, but Discord input is ahead of the completion
            # in the bridge's queue. Never steer a different turn or resubmit.
            while (await self.local.events.get())["method"] != "turn/completed":
                pass
            incoming = SimpleNamespace(
                guild=SimpleNamespace(id=1),
                channel=SimpleNamespace(id=2),
                author=SimpleNamespace(id=3, bot=False),
                webhook_id=None,
                attachments=[],
                is_system=lambda: False,
                id=55,
                content="late reply",
            )
            await session.submit(incoming)
            self.assertIn("not submitted", await out.answers.get())
            while session.active:
                await session.event(await second.events.get())
            self.assertEqual(await out.answers.get(), "**Local user**\nlocal")
            self.assertEqual(await out.answers.get(), "answer-2")
            self.count = 3
            incoming.id = 56
            await session.submit(incoming)
            while session.active:
                await session.event(await second.events.get())
            self.assertEqual(await out.answers.get(), "answer-4")

    async def test_permission_change_ends_paired_route(self):
        for change in (
            {"approvalPolicy": "never"},
            {"permissions": ":danger-full-access"},
        ):
            with self.subTest(change=change):
                async with asyncio.timeout(12):
                    tid = await self.idle_thread()
                    ready = asyncio.Event()
                    binding = SimpleNamespace(
                        failed=asyncio.Event(),
                        gateway=SimpleNamespace(ready=asyncio.Event()),
                    )
                    binding.gateway.ready.set()
                    task = asyncio.create_task(
                        run_route(
                            binding,
                            Route(1, 2, 3, tid, self.project),
                            self.endpoint,
                            self.token,
                            ":memory:",
                            ready.set,
                        )
                    )
                    try:
                        await ready.wait()
                        # Even a suspended Discord pump must see the safety stop.
                        binding.gateway.ready.clear()
                        await self.local.call(
                            "thread/settings/update", threadId=tid, **change
                        )
                        with self.assertRaisesRegex(BridgeError, "sandboxed"):
                            await task
                        self.assertIsNone(binding.inbox)
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)

    async def test_cli_discovers_one_manager_across_processes(self):
        # Real CLI entrypoints, local control sockets and two real Codex threads.
        # Supply this test server as the launching process. Stub Discord and storage.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        state = Path(temp.name)
        port = self.endpoint.rsplit(":", 1)[1]
        store(state / f"server-{port}.key", self.token)
        store(state / "bot-4.key", "fixture-not-a-credential")
        script = """
import asyncio, os, sys, runpy
from pathlib import Path
from bridge import storage
from bridge.discord_io import Gateway, Binding
state = Path(sys.argv.pop(1))
server_pid = int(sys.argv.pop(1))
os.getppid = lambda: server_pid
if sys.argv[1] in ("check", "run"):
    os.environ["CODEX_THREAD_ID"] = sys.argv[sys.argv.index("--thread")+1]
    if sys.argv[1] == "check":
        del sys.argv[2:]
storage.directory = lambda *, create=True: state
async def login(self,*args,**kw):
    self.ready.set()
    await asyncio.Future()
async def verify(self, **kw):
    self.sender = 'Test'
    return 3
Gateway.start = login
Binding.verify = verify
runpy.run_module('bridge',run_name='__main__')
"""

        async def launch(*args):
            return await asyncio.create_subprocess_exec(
                sys.executable,
                "-B",
                "-c",
                script,
                str(state),
                str(self.server_pid),
                *args,
                *([] if args[0] in ("check", "run") else ["--port", port]),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

        async def client(*args, expect=0):
            child = await launch(*args)
            try:
                out, err = await asyncio.wait_for(child.communicate(), 8)
                self.assertEqual(child.returncode, expect, err.decode())
                self.assertNotIn(b"fixture-not-a-credential", out + err)
                return (out + err).decode()
            finally:
                if child.returncode is None:
                    child.kill()
                    await child.wait()

        async def route(channel):
            tid = await self.idle_thread()
            return [
                "run",
                "--share-bot",
                "--bot",
                "4",
                "--guild",
                "1",
                "--user",
                "3",
                "--project",
                str(self.project),
                "--channel",
                str(channel),
                "--thread",
                tid,
            ]

        async with asyncio.timeout(30):
            first, second = await route(2), await route(5)
            checked = await client("check", "--thread", first[-1])
            self.assertIn("is loaded", checked)
            self.assertIn(f"PID {self.server_pid}", checked)
            self.assertIn(f"--port {port}", checked)
            self.assertIn(
                "not loaded",
                await client(
                    "check",
                    "--thread",
                    "00000000-0000-4000-8000-000000000001",
                    expect=1,
                ),
            )
            children = await asyncio.gather(launch(*first), launch(*second))
            try:
                lines = await asyncio.wait_for(
                    asyncio.gather(*(child.stdout.readline() for child in children)), 8
                )
                for child, line in zip(children, lines, strict=True):
                    if not line:
                        self.fail(
                            (await asyncio.wait_for(child.stderr.read(), 2)).decode()
                        )
                self.assertEqual(
                    sum(b"Registered bridge PID" in line for line in lines), 1, lines
                )
                idx = next(
                    i
                    for i, line in enumerate(lines)
                    if b"Registered bridge PID" in line
                )
                owner, caller = children[idx], children[1 - idx]
                self.assertIn(f"Registered bridge PID {owner.pid}".encode(), lines[idx])
                self.assertIn(b"Existing bridge: Sharing", lines[1 - idx])
                self.assertIn(f"manager PID {owner.pid}".encode(), lines[1 - idx])
                self.assertEqual(await asyncio.wait_for(caller.wait(), 5), 0)
                if idx:
                    first, second = second, first
                self.assertIn("Already registered", await client(*second))
                self.assertIn(
                    "different settings", await client(*second, "--approvals", expect=1)
                )
                status = await client("status")
                self.assertIn(f"PID {owner.pid}: 2 route(s), 1 bot connection", status)
                self.assertIn(
                    "Stopped thread", await client("stop", "--thread", first[-1])
                )
                self.assertIn(second[-1], await client("status"))
                self.assertIn(
                    "Stopped thread", await client("stop", "--thread", second[-1])
                )
                self.assertEqual(await asyncio.wait_for(owner.wait(), 5), 0)
                self.assertIn("No bridge registered", await client("status"))
            finally:
                for child in children:
                    if child.returncode is None:
                        child.kill()
                        await child.wait()

    async def test_gateway_through_server(self):
        # Only Discord network I/O is stubbed. Use the actual button callback,
        # message dispatcher, shared socket, approval resolution and final delivery.
        async with asyncio.timeout(15):
            tid = await self.idle_thread()
            route = Route(1, 2, 3, tid, self.project, True, True)
            client = Gateway(4, state=self.project)
            await client.on_ready()
            gateway = client.channels[2] = Binding(client, 1, 2)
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
            gateway.verify = AsyncMock(return_value=3)
            ready = asyncio.Event()
            task = asyncio.create_task(
                run_route(
                    gateway, route, self.endpoint, self.token, ":memory:", ready.set
                )
            )
            try:
                await ready.wait()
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
                await client.on_message(incoming)
                await client.on_message(incoming)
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
                negative = next(
                    b for b in view.children if b.label in ("Decline", "Cancel turn")
                )
                await negative.callback(interaction)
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
                await client.close()

    async def test_shared_turn_and_approval(self):
        await self.shared_turn_and_approval()

    async def extended_review(self, method, **turn):
        tid = await self.idle_thread(config={"features.request_permissions_tool": True})
        second, _ = await self.enterAsyncContext(connected(self.endpoint, self.token))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.output = Output()
        self.session = Session(
            Route(1, 2, 3, tid, self.project, True, True),
            second,
            self.output,
            db,
            asyncio.Event(),
        )
        self.session.active = await second.attach(tid, self.project)
        await self.local.call(
            "turn/start", threadId=tid, input=[{"type": "text", "text": "test"}], **turn
        )
        while self.output.cards.empty():
            event = await second.events.get()
            if event["method"] == "turn/completed":
                self.fail(f"No request for {self.tool}")
            if "id" in event:
                self.assertEqual(event["method"], method)
            await self.session.event(event)
        card = await self.output.cards.get()
        self.assertIsNotNone(card.decide, card.text)
        return card

    async def finish_review(self, card, answer):
        self.assertTrue(await card.decide(card, answer))
        self.assertFalse(await card.decide(card, answer))
        while True:
            event = await self.session.server.events.get()
            await self.session.event(event)
            if event["method"] == "turn/completed":
                break
        self.assertEqual(self.output.resolved.get_nowait(), "Resolved in Codex")
        self.assertFalse(self.session.pending)
        self.assertEqual(self.output.answers.get_nowait(), "**Local user**\ntest")
        self.assertEqual(self.output.answers.get_nowait(), "answer-2")
        self.assertEqual(self.count, 2)

    async def mcp_review(self):
        self.tool = "sample"
        self.command = {}
        return await self.extended_review("mcpServer/elicitation/request")

    def mcp_result(self):
        (output,) = self.tool_outputs
        return json.loads(output[-1]["text"])

    async def test_mcp_form(self):
        async with asyncio.timeout(20):
            card = await self.mcp_review()
            self.assertEqual(card.review.form.fields[0].key, "count")
            await self.finish_review(card, {"count": "4"})
            self.assertEqual(
                self.mcp_result(), {"action": "accept", "content": {"count": 4}}
            )

    async def test_mcp_url(self):
        async with asyncio.timeout(20):
            card = await self.mcp_review()
            self.assertIn("https://example.org/", card.text)
            decline = next(
                c for c in card.review.choices if c.result["action"] == "decline"
            )
            await self.finish_review(card, decline)
            self.assertEqual(self.mcp_result(), {"action": "decline"})

    async def test_user_input(self):
        self.tool = "request_user_input"
        self.command = {
            "questions": [
                {
                    "id": "colour",
                    "header": "Colour",
                    "question": "Choose a colour",
                    "options": [
                        {"label": "Blue", "description": "Cool"},
                        {"label": "Red", "description": "Warm"},
                    ],
                }
            ]
        }
        async with asyncio.timeout(15):
            card = await self.extended_review(
                "item/tool/requestUserInput",
                collaborationMode={
                    "mode": "plan",
                    "settings": {
                        "model": "gpt-5.4",
                        "reasoning_effort": None,
                        "developer_instructions": None,
                    },
                },
            )
            self.assertEqual(card.review.form.fields[0].key, "colour")
            await self.finish_review(card, {"colour": "Blue"})
            (output,) = self.tool_outputs
            self.assertEqual(
                json.loads(output), {"answers": {"colour": {"answers": ["Blue"]}}}
            )

    async def test_permissions(self):
        self.tool = "request_permissions"
        self.command = {
            "reason": "Offline fixture",
            "permissions": {"network": {"enabled": True}},
        }
        async with asyncio.timeout(15):
            card = await self.extended_review("item/permissions/requestApproval")
            self.assertTrue(
                any(
                    c.confirm
                    and c.result["permissions"].get("network", {}).get("enabled")
                    for c in card.review.choices
                )
            )
            deny = next(c for c in card.review.choices if c.result["permissions"] == {})
            await self.finish_review(card, deny)
            (output,) = self.tool_outputs
            result = json.loads(output)
            self.assertEqual(result["scope"], "turn")
            self.assertFalse(any(result["permissions"].values()))

    async def test_read_grant(self):
        self.tool = "request_permissions"
        path = str(self.project / "read-only-test")
        self.command = {
            "reason": "Read fixture",
            "permissions": {"file_system": {"read": [path]}},
        }
        async with asyncio.timeout(15):
            card = await self.extended_review("item/permissions/requestApproval")
            grant = next(
                c for c in card.review.choices if c.result.get("strictAutoReview")
            )
            await self.finish_review(card, grant)
            (output,) = self.tool_outputs
            result = json.loads(output)
            self.assertEqual(result["scope"], "turn")
            self.assertIs(result["strict_auto_review"], True)
            self.assertFalse(result["permissions"].get("network"))
            fs = result["permissions"]["file_system"]
            self.assertEqual(fs["read"], [path])
            self.assertFalse(fs.get("write"))

    async def file_review(self):
        # The fixture model lacks a standalone apply_patch tool. Codex detects
        # this syntax and routes the edit through file-change approval.
        self.command = {
            "cmd": "apply_patch <<'PATCH'\n*** Begin Patch\n*** Add File: demo.txt\n+fixture\n*** End Patch\nPATCH",
            "login": False,
        }
        async with asyncio.timeout(15):
            card = await self.extended_review("item/fileChange/requestApproval")
            self.assertIn("demo.txt", card.text)
            self.assertIn("fixture", card.text)
            self.assertIn(
                {"decision": "accept"}, [c.result for c in card.review.choices]
            )
            return card

    async def test_file_change(self):
        async with asyncio.timeout(20):
            card = await self.file_review()
            await self.finish_review(card, card.deny)
            self.assertFalse((self.project / "demo.txt").exists())

    async def test_accept_file_change_once(self):
        async with asyncio.timeout(20):
            card = await self.file_review()
            once = next(
                c for c in card.review.choices if c.result == {"decision": "accept"}
            )
            await self.finish_review(card, once)
            self.assertEqual((self.project / "demo.txt").read_text().strip(), "fixture")


class CliServer(ServerFixture):
    @unittest.skipUnless(os.name == "nt", "Windows server job")
    async def test_forced_exit_releases_server_and_key(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        (self.project / "config.toml").write_text(
            "[features]\nplugins = false\n[analytics]\nenabled = false\n"
        )
        self.env.update(
            USERPROFILE=str(self.project),
            LOCALAPPDATA=str(self.project),
            CODEX_DISCORD_CODEX=self.args[0],
            PYTHONPATH=str(Path(__file__).resolve().parents[2]),
        )
        key = self.project / ".codex-discord-bridge" / f"server-{port}.key"
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "bridge",
            "serve",
            "--port",
            str(port),
            cwd=self.project,
            env=self.env,
            stdin=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(22):
                while not (token := read(key)):
                    self.assertIsNone(child.returncode)
                    await asyncio.sleep(0.05)
                async with connected(f"ws://127.0.0.1:{port}", token):
                    (server,) = psutil.Process(child.pid).children()
                    self.assertTrue(server.is_running())
        finally:
            if child.returncode is None:
                child.kill()
            await asyncio.wait_for(child.wait(), 5)
        async with asyncio.timeout(5):
            while server.is_running() or key.exists():
                await asyncio.sleep(0.05)


class DesktopPipes:
    """Stand in for the GUI process; send and receive its stdio JSONL."""

    def __init__(self, child):
        self.child = child

    async def send(self, data):
        self.child.stdin.write(data.encode() + b"\n")
        await self.child.stdin.drain()

    async def __aiter__(self):
        async for line in self.child.stdout:
            yield line


class DesktopRelay(ServerFixture):
    async def run_desktop(self, tcp):
        self.env["CODEX_DISCORD_NATIVE_CLI"] = self.args[0]
        script = """
import sys
from pathlib import Path
from bridge import desktop, relay
relay.directory = Path.cwd
if sys.argv.pop(1) == 'tcp':
    relay.private_unix = relay.loopback
desktop.runtime()
"""
        cli = [sys.executable, "-B", "-c", script, "tcp" if tcp else "unix"]
        state = self.project
        if (not tcp or os.name == "nt") and os.environ.get(
            "BRIDGE_TEST_DESKTOP_RUNTIME"
        ):
            cli = [os.environ["BRIDGE_TEST_DESKTOP_RUNTIME"]]
            if os.name == "nt":
                self.env["USERPROFILE"] = str(self.project)
                state = self.project / ".codex-discord-bridge"
            else:
                # Keep the installed adapter out of the operator's home and
                # the Unix socket path below macOS's 104-byte limit.
                home = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))
                self.env["HOME"] = home
                state = Path(home) / ".codex-discord-bridge"
        else:
            self.env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        child = await asyncio.create_subprocess_exec(
            *cli,
            "-c",
            "features.shell_snapshot=false",
            *self.args[1:],
            cwd=self.project,
            env=self.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=32 << 20,
        )

        async def close():
            child.stdin.close()
            try:
                await asyncio.wait_for(child.wait(), 10)
            except TimeoutError:
                child.kill()
                await child.wait()
                raise
            self.assertEqual(child.returncode, 0)
            if hasattr(self, "server"):
                self.assertFalse(self.server.is_running())
            self.assertFalse(list(state.glob("server-*.key")))
            if not tcp and hasattr(self, "endpoint"):
                self.assertFalse(Path(self.endpoint[7:]).exists())

        self.addAsyncCleanup(close)
        self.local = Codex(DesktopPipes(child))
        reader = asyncio.create_task(self.local.read())

        async def cancel():
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

        self.addAsyncCleanup(cancel)
        await self.local.initialize()
        (server,) = [
            p
            for p in psutil.Process(child.pid).children(recursive=True)
            if p.name().lower() in ("codex", "codex.exe") and listener(p.cmdline())
        ]
        self.server = server
        self.endpoint = listener(server.cmdline())
        self.token = None
        if tcp:
            port = self.endpoint.rsplit(":", 1)[1]
            self.token = read(state / f"server-{port}.key")
            self.assertNotIn(self.token, server.cmdline())
            with self.assertRaises(InvalidStatus) as rejected:
                async with connected(self.endpoint, "invalid"):
                    self.fail("Server accepted an invalid capability")
            self.assertEqual(rejected.exception.response.status_code, 401)
        else:
            self.assertTrue(self.endpoint.startswith("unix:///"))
            # Match discovery: the advertised path may be a symlink to Codex's
            # protected socket, not the actual path passed to the bridge.
            self.endpoint = "unix://" + str(private_socket(Path(self.endpoint[7:])))
        mode = (
            "workspace-write" if not tcp and sys.platform == "darwin" else "read-only"
        )
        await self.shared_turn_and_approval(mode)

    @unittest.skipIf(os.name == "nt", "Unix socket only")
    async def test_desktop_unix(self):
        await self.run_desktop(False)

    async def test_desktop_loopback(self):
        await self.run_desktop(True)
