"""Exercise sharing without a real Discord account, credentials or Codex."""

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch
from uuid import uuid4

import discord
from bridge.__main__ import parse
from bridge.codex import BridgeError, CodexDisconnected
from bridge.control import election
from bridge.hub import Hub
from bridge.session import Session


class Sharing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.hub = Hub(self.state, "test", None)
        self.logins = []
        self.verified = []
        self.crashes = {}

        async def start(bot, token, **kwargs):
            self.logins.append(bot.bot_id)
            bot.ready.set()
            await asyncio.Future()

        async def verify(binding, **kwargs):
            self.verified.append(binding.expected)
            binding.sender = "Mock"
            return 3

        async def run(binding, route, endpoint, bearer, state, started):
            if route.channel == 999:
                raise BridgeError("Wrong project")
            binding.inbox = asyncio.Queue()
            binding.route = route
            signal = self.crashes[route.thread] = asyncio.Event()
            started()
            await signal.wait()
            raise BridgeError("Test route failure")

        for name, func in (
            ("bridge.hub.Gateway.start", start),
            ("bridge.hub.Binding.verify", verify),
            ("bridge.hub.run_route", run),
        ):
            self.enterContext(patch(name, func))
        self.addAsyncCleanup(self.hub.close)

    def args(self, channel, bot=1, shared=True, thread=None):
        return parse(
            [
                "run",
                "--project",
                str(Path.cwd()),
                "--bot",
                str(bot),
                "--guild",
                "2",
                "--channel",
                str(channel),
                "--thread",
                thread or str(uuid4()),
                "--user",
                "3",
                *(["--share-bot"] if shared else []),
            ]
        )

    async def test_simultaneous_routes_use_one_gateway_and_isolate_input(self):
        a, b = self.args(10), self.args(20)
        await asyncio.gather(self.hub.attach(a, "fake"), self.hub.attach(b, "fake"))
        self.assertEqual(self.logins, [1])
        gateway = self.hub.links[1].bot
        msg = SimpleNamespace(
            channel=SimpleNamespace(id=20),
            guild=SimpleNamespace(id=2),
            author=SimpleNamespace(id=3, bot=False),
            webhook_id=None,
        )
        await gateway.on_message(msg)
        self.assertTrue(gateway.channels[10].inbox.empty())
        self.assertIs(gateway.channels[20].inbox.get_nowait(), msg)
        await self.hub.stop(a.thread)
        self.assertNotIn(10, gateway.channels)
        await gateway.on_message(msg)
        self.assertIs(gateway.channels[20].inbox.get_nowait(), msg)
        await self.hub.stop(b.thread)
        self.assertFalse(self.hub.links)
        self.assertTrue(self.hub.idle.is_set())

    async def test_duplicate_attach_and_conflicts(self):
        a = self.args(10)
        result = await asyncio.gather(
            self.hub.attach(a, "fake"), self.hub.attach(a, "fake")
        )
        self.assertIn("Already registered", result[1])
        for other in (
            self.args(10),
            self.args(20, thread=a.thread),
            self.args(20, shared=False),
            self.args(10, bot=2),
            self.args(999),
        ):
            with self.assertRaises(BridgeError):
                await self.hub.attach(other, "fake")
        with self.assertRaises(BridgeError):
            await self.hub.attach(self.args(20), "different")
        self.assertEqual(self.logins, [1])
        self.assertEqual(list(self.hub.routes), [a.thread])

    async def test_bot_and_route_failures_are_independent(self):
        a, b, c = self.args(10), self.args(20), self.args(30, bot=2, shared=False)
        for route in (a, b, c):
            await self.hub.attach(route, "fake")
        self.assertEqual(self.logins, [1, 2])
        self.crashes[a.thread].set()
        await asyncio.wait_for(self.hub.routes[a.thread].task, 1)
        self.assertEqual(list(self.hub.links[1].bot.channels), [20])
        self.hub.links[1].bot.channels[20].failed.set()
        await asyncio.wait_for(self.hub.routes[b.thread].task, 1)
        self.assertEqual(list(self.hub.links), [2])
        self.assertEqual(self.hub.routes[c.thread].phase, "live")

    async def test_wrong_owner_releases_route_for_retry(self):
        args = self.args(10)
        args.user = 7
        with self.assertRaisesRegex(BridgeError, "application owner"):
            await self.hub.attach(args, "fake")
        self.assertFalse(self.hub.routes)
        self.assertFalse(self.hub.links)
        self.assertTrue(self.hub.idle.is_set())
        args.user = 3
        await self.hub.attach(args, "fake")
        self.assertEqual(self.hub.routes[args.thread].phase, "live")

    async def test_last_failure_not_confused_with_orderly_stop(self):
        first, other = self.args(10), self.args(20)
        await self.hub.attach(first, "fake")
        await self.hub.attach(other, "fake")
        self.crashes[first.thread].set()
        await self.hub.routes[first.thread].task
        self.assertEqual(self.hub.routes[other.thread].phase, "live")
        await self.hub.stop(other.thread)
        self.assertIsNone(self.hub.last_error)
        await self.hub.attach(first, "fake")
        self.crashes[first.thread].set()
        await self.hub.idle.wait()
        self.assertIn("Test route failure", str(self.hub.last_error))

    async def test_login_failures_are_specific_and_redacted(self):
        for error, hint in (
            (discord.LoginFailure("private text"), "token"),
            (discord.PrivilegedIntentsRequired(None), "Message Content Intent"),
            (
                BridgeError("Token does not match the specified Discord bot."),
                "does not match",
            ),
        ):
            with (
                self.subTest(error=type(error).__name__),
                patch("bridge.hub.Gateway.start", side_effect=error),
                self.assertRaisesRegex(BridgeError, hint) as failure,
            ):
                await self.hub.attach(self.args(10), "fake")
            self.assertNotIn("private text", str(failure.exception))

    async def test_intent_close_before_ready(self):
        # Client.connect(reconnect=False) dispatches disconnect, then raises 4014.
        closed = discord.ConnectionClosed(None, shard_id=None, code=4014)
        ws = SimpleNamespace(open=False, poll_event=AsyncMock(side_effect=closed))

        async def connect(bot, token, *, reconnect):
            await bot.connect(reconnect=reconnect)

        with (
            patch("bridge.hub.Gateway.start", connect),
            patch("discord.gateway.DiscordWebSocket.from_client", return_value=ws),
            self.assertRaisesRegex(BridgeError, "Message Content Intent"),
        ):
            await self.hub.attach(self.args(10), "fake")

    async def test_sender_and_access_warning_reach_probe_and_run_callers(self):
        async def verify(binding, **kwargs):
            binding.sender = "🪐"
            binding.warning = "Other visible channels: 42"
            return 3

        with (
            patch("bridge.hub.Binding.verify", verify),
            patch("bridge.hub.probe", return_value=123),
        ):
            args = self.args(10)
            args.command = "probe"
            probe = await self.hub.probe(args, "fake")
            live = await self.hub.attach(self.args(10), "fake")
        for result in (probe, live):
            result.encode("cp1252")
            self.assertIn("Other visible channels: 42", result)

    async def test_concurrent_reader_is_not_a_manager(self):
        with election(self.state, "one") as (record, _):
            lease = record.with_suffix(".lock")
        # Simulate the short shared-read phase of a simultaneous startup.
        reader = sqlite3.connect(lease, timeout=0)
        self.addCleanup(reader.close)
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        with election(self.state, "one") as (_, owner):
            self.assertTrue(owner)
            with election(self.state, "one") as (_, second):
                self.assertFalse(second)

    async def test_election_is_per_endpoint_and_recovers_stale_record(self):
        with election(self.state, "one") as (record, owner):
            self.assertTrue(owner)
            with election(self.state, "one") as (_, second):
                self.assertFalse(second)
            with election(self.state, "two") as (_, other):
                self.assertTrue(other)
        record.write_text("stale")
        with election(self.state, "one") as (_, owner):
            self.assertTrue(owner)
            self.assertFalse(record.exists())

    async def test_reconnect_reverifies_every_channel_and_reuses_gateway(self):
        a, b = self.args(10), self.args(20)
        await asyncio.gather(self.hub.attach(a, "fake"), self.hub.attach(b, "fake"))
        previous = self.hub.links[1].bot
        await previous.on_disconnect()
        timer = previous.suspension
        await previous.on_disconnect()
        self.assertIs(previous.suspension, timer)
        self.assertIn("suspended:", self.hub.status())
        self.assertIn("(suspended)", await self.hub.attach(a, "fake"))
        await previous.on_resumed()
        self.assertTrue(timer.cancelled())
        self.assertIn("live:", self.hub.status())
        previous.disconnect_routes()
        async with asyncio.timeout(4):
            while len(self.verified) < 4 or any(
                r.phase != "live" for r in self.hub.routes.values()
            ):
                await asyncio.sleep(0.01)
        self.assertIsNot(self.hub.links[1].bot, previous)
        self.assertEqual(self.logins, [1, 1])
        self.assertEqual(set(self.hub.links[1].bot.channels), {10, 20})
        self.assertFalse(previous.channels)

    async def test_codex_disconnect_rechecks_same_route_and_approval_mode(self):
        attempts = []

        async def disconnect(binding, route, endpoint, bearer, state, started):
            attempts.append((route, endpoint))
            started()
            if len(attempts) == 1:
                raise CodexDisconnected("fixture")

        args = self.args(10)
        args.all_approvals = True
        with (
            patch("bridge.hub.run_route", disconnect),
            patch("bridge.hub.asyncio.sleep") as sleep,
        ):
            await self.hub.attach(args, "fake")
            await asyncio.wait_for(self.hub.idle.wait(), 2)
        sleep.assert_awaited_once_with(2)
        first, second = attempts
        self.assertEqual(first, second)
        self.assertTrue(second[0].extended and second[0].approvals)
        self.assertEqual(len(self.verified), 2)

    async def test_successful_reconnect_resets_budget(self):
        async def intermittent(binding, route, endpoint, bearer, state, started):
            started()
            if len(self.logins) < 6:
                binding.gateway.disconnect_routes()
                await asyncio.Future()

        args = self.args(10)
        with (
            patch("bridge.hub.run_route", intermittent),
            patch("bridge.hub.asyncio.sleep") as sleep,
        ):
            await self.hub.attach(args, "fake")
            await asyncio.wait_for(self.hub.routes[args.thread].task, 2)
        self.assertEqual(sleep.await_args_list, [call(2)] * 5)
        self.assertEqual(len(self.verified), 6)

    async def test_persistent_disconnect_exhausts_budget(self):
        args = self.args(10)
        await self.hub.attach(args, "fake")
        with (
            patch("bridge.hub.Gateway.start", side_effect=ConnectionError),
            patch("bridge.hub.asyncio.sleep") as sleep,
        ):
            self.hub.links[1].bot.disconnect_routes()
            await asyncio.wait_for(self.hub.routes[args.thread].task, 2)
        self.assertEqual(sleep.await_args_list, [call(2), call(4), call(8)])
        self.assertFalse(self.hub.links)

    async def test_unresolved_suspension_stops_without_retry(self):
        await self.hub.attach(self.args(10), "fake")
        gateway = self.hub.links[1].bot
        await gateway.on_disconnect()
        gateway.expire_suspension()
        await asyncio.wait_for(self.hub.idle.wait(), 1)
        self.assertEqual(len(self.logins), 1)
        self.assertIn("five minutes", str(self.hub.last_error))

    async def test_disconnect_while_delivery_uncertain_does_not_reconnect(self):
        server = SimpleNamespace(call=AsyncMock(side_effect=TimeoutError))
        incoming = SimpleNamespace(
            channel=SimpleNamespace(id=10),
            guild=SimpleNamespace(id=2),
            author=SimpleNamespace(id=3, bot=False),
            webhook_id=None,
            id=77,
            attachments=[],
            content="hello",
            is_system=lambda: False,
        )
        warning = AsyncMock()

        async def uncertain(binding, route, endpoint, bearer, state, started):
            async def interrupted(*args, **kwargs):
                binding.gateway.disconnect_routes()
                await asyncio.Future()

            warning.side_effect = interrupted
            binding.target = SimpleNamespace(send=warning)
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            started()
            await Session(route, server, binding, db, binding.failed).submit(incoming)

        with patch("bridge.hub.run_route", uncertain):
            await self.hub.attach(self.args(10), "fake")
            await asyncio.wait_for(self.hub.idle.wait(), 1)
            self.assertIn("Delivery unconfirmed", str(self.hub.last_error))
            self.assertEqual(len(self.logins), 1)
            server.call.assert_awaited_once()
            warning.assert_awaited_once()

    async def test_fresh_gateway_retains_original_channel_snapshot(self):
        snapshot = {1: (0, 8)}
        seen = []

        async def verify(binding, **kwargs):
            seen.append(binding.snapshot)
            if binding.snapshot is not None:
                raise BridgeError("Channel permissions changed.")
            binding.sender = "Bot"
            binding.snapshot = snapshot
            return 3

        with (
            patch("bridge.hub.Binding.verify", verify),
            patch("bridge.hub.asyncio.sleep") as delay,
        ):
            await self.hub.attach(self.args(10), "fake")
            self.hub.links[1].bot.disconnect_routes()
            await asyncio.wait_for(self.hub.idle.wait(), 1)
            self.assertEqual(seen, [None, snapshot])
            self.assertIn("Channel permissions changed", str(self.hub.last_error))
            delay.assert_awaited_once_with(2)

    async def test_failed_send_reconnects_once_unless_access_revoked(self):
        async def check(revoke):
            args = self.args(10)
            send = AsyncMock()

            async def fail_send(binding, route, endpoint, bearer, state, started):
                def fail(*args, **kwargs):
                    if revoke:
                        binding.failed.set()
                    raise ConnectionError

                started()
                if not send.await_count:
                    send.side_effect = fail
                    binding.target = SimpleNamespace(send=send)
                    await binding.say("hello")

            with (
                self.subTest(revoked=revoke),
                patch("bridge.hub.run_route", fail_send),
                patch("bridge.hub.asyncio.sleep") as sleep,
            ):
                await self.hub.attach(args, "fake")
                await asyncio.wait_for(self.hub.routes[args.thread].task, 2)
                self.assertEqual(sleep.await_count, 0 if revoke else 1)
                send.assert_awaited_once()

        await check(False)
        await check(True)
