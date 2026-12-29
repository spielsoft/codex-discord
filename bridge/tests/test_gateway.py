import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
import discord
from bridge.codex import BridgeError, Codex
from bridge.discord_io import Binding, Card, Gateway
from bridge.hub import guarded
from bridge.runtime import pump, run_route
from bridge.session import Route


class Safety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        target = Mock(spec=discord.TextChannel)
        target.id = 15
        target.overwrites = {}
        target.guild = Obj(
            id=10,
            unavailable=False,
            me=Obj(display_name="Test bot"),
            default_role=object(),
            channels=[target],
        )
        target.is_news.return_value = False
        self.bot_perm = Obj(view_channel=True, send_messages=True, administrator=False)
        self.everyone = Obj(view_channel=False)
        target.permissions_for.side_effect = lambda user: (
            self.bot_perm if user is target.guild.me else self.everyone
        )
        self.app = Obj(owner=Obj(id=20), team=None, interactions_endpoint_url=None)
        self.fake = Obj(
            ready=asyncio.Event(),
            bot_id=5,
            user=Obj(id=5),
            guilds=[target.guild],
            get_channel=Mock(return_value=target),
            application_info=AsyncMock(return_value=self.app),
        )

        self.binding = Binding(self.fake, 10, 15)
        self.fake.ready.set()
        self.fake.channels = {15: self.binding}

    async def test_settings_failure_revokes_queued_input_before_worker_wakes(self):
        ready = asyncio.Event()
        route = Route(10, 15, 20, "only", Path.cwd())
        message = Obj(
            guild=Obj(id=10),
            channel=Obj(id=15),
            author=Obj(id=20, bot=False),
            id=1,
            webhook_id=None,
            is_system=lambda: False,
            attachments=[],
            content="test",
        )
        binding = self.binding

        class Socket:
            send = AsyncMock()

            async def __aiter__(self):
                await ready.wait()
                # Both tasks become runnable in the same event-loop iteration.
                await binding.on_message(message)
                yield json.dumps(
                    {
                        "method": "thread/settings/updated",
                        "params": {
                            "threadId": route.thread,
                            "threadSettings": {
                                "cwd": str(route.project),
                                "approvalPolicy": "never",
                                "sandboxPolicy": {"type": "workspaceWrite"},
                            },
                        },
                    }
                )

        server = Codex(Socket())
        server.scope = (route.thread, route.project)
        server.attach = AsyncMock(return_value=None)

        @asynccontextmanager
        async def connection(endpoint, bearer):
            reader = asyncio.create_task(server.read())
            try:
                yield server, reader
            finally:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)

        with (
            patch("bridge.runtime.connected", connection),
            self.assertRaisesRegex(BridgeError, "sandboxed"),
        ):
            await guarded(
                binding, run_route(binding, route, "test", None, ":memory:", ready.set)
            )
        server.ws.send.assert_not_awaited()

    async def test_private_channel_and_owner(self):
        self.assertEqual(await Binding.verify(self.binding), 20)
        self.everyone.view_channel = True
        with self.assertRaises(BridgeError):
            await Binding.verify(self.binding)
        self.assertEqual(
            await Binding.verify(self.binding, allow_public_probe=True), 20
        )
        self.bot_perm.administrator = True
        with self.assertRaises(BridgeError):
            await Binding.verify(self.binding, allow_public_probe=True)

    async def test_guild_outage_revokes_only_its_routes_even_with_cached_channel(self):
        gateway = Gateway(5, state=Path.cwd())
        self.addAsyncCleanup(gateway.close)
        gateway.get_channel = self.fake.get_channel
        current = gateway.channels[15] = Binding(gateway, 10, 15)
        other = gateway.channels[16] = Binding(gateway, 11, 16)
        current.reverify()
        guild = current.target.guild
        guild.unavailable = True
        await gateway.on_guild_unavailable(guild)
        self.assertTrue(current.failed.is_set())
        self.assertFalse(other.failed.is_set())
        with self.assertRaises(BridgeError):
            Binding(gateway, 10, 15).reverify()
        guild.unavailable = False
        await gateway.on_guild_available(guild)
        self.assertTrue(current.failed.is_set())
        self.assertFalse(other.failed.is_set())

    async def test_access_outside_channel_and_role_change(self):
        target = self.fake.get_channel(15)
        other = Obj(id=16, permissions_for=Mock(return_value=self.everyone))
        target.guild.channels.append(other)
        other.permissions_for.return_value = Obj(view_channel=True)
        await Binding.verify(self.binding)
        self.assertIn("16", self.binding.warning)
        with self.assertNoLogs("bridge.discord_io", level="WARNING"):
            Gateway.recheck(self.fake)
        self.fake.guilds.append(Obj(id=11))
        with self.assertLogs("bridge.discord_io", level="WARNING") as logs:
            Gateway.recheck(self.fake)
            Gateway.recheck(self.fake)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("other servers: 1", logs.output[0])
        self.binding.failed = asyncio.Event()
        self.everyone.view_channel = True
        Gateway.recheck(self.fake)
        self.assertTrue(self.binding.failed.is_set())

    async def test_wrong_server_or_bot(self):
        for expected in [(5, 11, 15), (6, 10, 15)]:
            self.binding.expected = expected
            with self.assertRaises(BridgeError):
                await Binding.verify(self.binding)

    async def test_shutdown(self):
        gateway = Gateway(5, state=Path.cwd())
        self.addAsyncCleanup(gateway.close)
        binding = gateway.channels[15] = Binding(gateway, 10, 15)
        gateway.get_channel = self.fake.get_channel
        binding.reverify()
        await gateway.on_guild_channel_update(None, Obj(id=16))
        self.assertFalse(binding.failed.is_set())
        binding.target.overwrites = {
            discord.Object(6): discord.PermissionOverwrite(send_messages=True)
        }
        await gateway.on_guild_channel_update(None, binding.target)
        self.assertTrue(binding.failed.is_set())
        binding.target.overwrites = {}
        binding.failed.clear()
        await gateway.on_ready()
        await gateway.on_disconnect()
        self.assertFalse(binding.failed.is_set())
        self.assertFalse(gateway.ready.is_set())
        gateway.disconnect_routes()
        self.assertTrue(binding.failed.is_set())

    async def test_resume_and_repeat_ready_reject_changed_overwrites(self):
        for event in ("on_resumed", "on_ready"):
            gateway = Gateway(5, state=Path.cwd())
            self.addAsyncCleanup(gateway.close)
            binding = gateway.channels[15] = self.binding
            binding.gateway = gateway
            gateway.get_channel = self.fake.get_channel
            target = gateway.get_channel(15)
            target.overwrites = {}
            binding.failed.clear()
            binding.reverify()
            await gateway.on_ready()
            await gateway.on_disconnect()
            target.overwrites = {
                discord.Object(6): discord.PermissionOverwrite(view_channel=True)
            }
            queue = asyncio.Queue()
            queue.put_nowait(Obj(content="queued instruction"))
            queue.put_nowait({"method": "turn/completed"})
            session = Obj(
                server=Obj(events=queue),
                failed=binding.failed,
                submit=AsyncMock(),
                event=AsyncMock(),
            )
            worker = asyncio.create_task(pump(session, gateway.ready))
            await asyncio.sleep(0)
            await getattr(gateway, event)()
            self.assertTrue(binding.failed.is_set())
            with self.assertRaises(BridgeError):
                await asyncio.wait_for(worker, 1)
            session.submit.assert_not_awaited()
            session.event.assert_not_awaited()

    async def test_no_optional_voice_warnings_on_first_connection(self):
        with (
            patch.object(discord.VoiceClient, "warn_nacl", True),
            patch.object(discord.VoiceClient, "warn_dave", True, create=True),
            self.assertNoLogs("discord.client", level="WARNING"),
        ):
            gateway = Gateway(5, state=Path.cwd())
            self.addAsyncCleanup(gateway.close)

    async def test_reply_waits_for_resume_and_old_views_cannot_approve_offline(self):
        gateway = Gateway(5, state=Path.cwd())
        self.addAsyncCleanup(gateway.close)
        binding = gateway.channels[15] = self.binding
        binding.gateway = gateway
        gateway.get_channel = self.fake.get_channel
        binding.reverify()
        await gateway.on_ready()
        route = Route(10, 15, 20, "only", Path.cwd(), True)
        server = Obj(events=asyncio.Queue(), attach=AsyncMock(return_value="turn"))

        @asynccontextmanager
        async def connection(endpoint, bearer):
            reader = asyncio.Future()
            try:
                yield server, reader
            finally:
                reader.cancel()

        self.enterContext(patch("bridge.runtime.connected", connection))
        started = asyncio.Event()
        task = asyncio.create_task(
            run_route(binding, route, "test", None, ":memory:", started.set)
        )

        async def stop():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        self.addAsyncCleanup(stop)
        await asyncio.wait_for(started.wait(), 1)
        await gateway.on_disconnect()
        decide = AsyncMock()
        card = Card(route, "decision", decide, "decline", binding)
        card.message = Obj(id=1)
        click = Obj(
            message=card.message,
            guild_id=10,
            channel_id=15,
            user=Obj(id=20, bot=False),
            response=AsyncMock(),
            followup=AsyncMock(),
        )
        await card.choose(click, "accept")
        decide.assert_not_awaited()
        click.response.send_message.assert_awaited_once()
        card.stop()
        delivered = asyncio.Event()
        binding.target.send = AsyncMock(
            side_effect=lambda *args, **kwargs: delivered.set()
        )
        item = {
            "id": "reply",
            "type": "agentMessage",
            "text": "one reply",
            "phase": "final_answer",
        }
        await server.events.put(
            {
                "method": "item/completed",
                "params": {"threadId": "only", "turnId": "turn", "item": item},
            }
        )
        await server.events.put(
            {
                "method": "turn/completed",
                "params": {
                    "threadId": "only",
                    "turn": {"id": "turn", "status": "completed"},
                },
            }
        )
        await asyncio.sleep(0)
        binding.target.send.assert_not_awaited()
        await gateway.on_resumed()
        await asyncio.wait_for(delivered.wait(), 1)
        binding.target.send.assert_awaited_once_with("one reply", suppress_embeds=True)
        server.attach.assert_awaited_once()
        self.assertIs(binding.inbox, server.events)
        self.assertFalse(task.done())

    async def test_ready_replaces_target_and_restores_access_monitoring(self):
        gateway = Gateway(5, state=Path.cwd())
        self.addAsyncCleanup(gateway.close)
        binding = gateway.channels[15] = self.binding
        binding.gateway = gateway
        gateway.get_channel = self.fake.get_channel
        binding.reverify()
        await gateway.on_ready()
        await gateway.on_disconnect()
        old = binding.target
        fresh = Mock(spec=discord.TextChannel, id=15, guild=old.guild, overwrites={})
        fresh.is_news.return_value = False
        fresh.permissions_for.side_effect = old.permissions_for.side_effect
        gateway.get_channel.return_value = fresh
        await gateway.on_ready()
        self.assertIs(binding.target, fresh)
        gateway.get_channel.return_value = old
        await gateway.on_guild_available(old.guild)
        self.assertIs(binding.target, old)
        self.everyone.view_channel = True
        await gateway.on_guild_role_update(None, None)
        self.assertTrue(binding.failed.is_set())

    async def test_send_transport_errors_disconnect_without_replay(self):
        gateway = Gateway(5, state=Path.cwd())
        await gateway.on_ready()
        self.addAsyncCleanup(gateway.close)
        for error in (
            aiohttp.ServerDisconnectedError(),
            RuntimeError("Session is closed"),
            discord.HTTPException(Obj(status=503, reason="unavailable"), "private"),
            OSError(101, "unreachable"),
        ):
            for card in (False, True):
                with self.subTest(error=error, card=card):
                    binding = Binding(gateway, 10, 15)
                    binding.target = gateway.get_partial_messageable(15)
                    gateway.http.request = AsyncMock(side_effect=error)
                    with self.assertRaises(BridgeError) as failure:
                        if card:
                            await binding.card("request", None, None)
                        else:
                            await binding.say("hello")
                    self.assertNotIn("private", str(failure.exception))
                    self.assertTrue(binding.disconnected)
                    gateway.http.request.assert_awaited_once()

    async def test_denied_send_is_not_a_disconnect(self):
        self.binding.target = self.fake.get_channel(15)
        self.binding.target.send.side_effect = discord.Forbidden(
            Obj(status=403, reason="denied"), "private"
        )
        with self.assertRaises((BridgeError, discord.Forbidden)):
            await self.binding.say("hello")
        self.assertFalse(self.binding.disconnected)

    async def test_failed_edit_never_reactivates_buttons_or_masks_shutdown(self):
        gateway = Gateway(5, state=Path.cwd())
        self.addAsyncCleanup(gateway.close)
        gateway.http.request = AsyncMock(side_effect=aiohttp.ServerDisconnectedError())
        card = Card(None, "request", AsyncMock(), "decline")
        card.message = gateway.get_partial_messageable(15).get_partial_message(12)
        with self.assertLogs("bridge.discord_io", level="WARNING"):
            await card.close("Stopped")
        self.assertTrue(card.closed)
        self.assertTrue(card.is_finished())
        gateway.http.request.assert_awaited_once()

    async def test_thread_close_finishes_card_cleanup_and_preserves_reason(self):
        server = Obj(events=asyncio.Queue(), attach=AsyncMock(return_value="turn"))
        params = {"threadId": "only", "turnId": "turn"}
        server.events.put_nowait(
            {"id": 12, "method": "item/fileChange/requestApproval", "params": params}
        )
        server.events.put_nowait({"method": "thread/closed", "params": params})
        closed = asyncio.Event()

        async def close(status):
            await asyncio.sleep(0.01)
            closed.set()

        @asynccontextmanager
        async def connection(endpoint, bearer):
            reader = asyncio.Future()
            try:
                yield server, reader
            finally:
                reader.cancel()

        bot = self.binding
        started = Mock()
        bot.card = AsyncMock(return_value=Obj(close=close))
        route = Route(10, 15, 20, "only", Path.cwd(), True)
        with (
            patch("bridge.runtime.connected", connection),
            self.assertRaisesRegex(BridgeError, "shared thread closed"),
        ):
            await asyncio.wait_for(
                guarded(bot, run_route(bot, route, "test", None, ":memory:", started)),
                2,
            )
        started.assert_called_once_with()
        self.assertTrue(closed.is_set())

    async def test_no_discord_session_for_different_owner(self):
        self.app.team = object()
        with self.assertRaises(BridgeError):
            await Binding.verify(self.binding)

    async def test_existing_interactions_endpoint_allows_only_local_decisions(self):
        self.app.interactions_endpoint_url = "https://example.invalid/interaction"
        self.assertEqual(await Binding.verify(self.binding), 20)
        with self.assertRaisesRegex(BridgeError, "Interactions Endpoint"):
            await Binding.verify(self.binding, approvals=True)

    async def test_identify_waits_only_for_same_bot_slot(self):
        self.fake.state_directory = Path.cwd()
        with (
            patch("bridge.discord_io.identify_delay", side_effect=[3, 0]) as claim,
            patch("bridge.discord_io.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            await Gateway.before_identify_hook(self.fake, None, initial=True)
            sleep.assert_awaited_once_with(3)
            self.assertEqual(claim.call_count, 2)
            claim.assert_called_with(Path.cwd(), 5)
            self.fake.user.id = 11
            with self.assertRaisesRegex(BridgeError, "Token does not match"):
                await Gateway.before_identify_hook(self.fake, None, initial=True)
