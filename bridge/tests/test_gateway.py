import asyncio
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import discord
from bridge.codex import BridgeError
from bridge.discord_io import Gateway
from bridge.runtime import service
from bridge.session import Route


class Safety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        target = Mock(spec=discord.TextChannel)
        target.id = 15
        target.guild = Obj(
            id=10,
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
            expected=(5, 10, 15),
            user=Obj(id=5),
            guilds=[target.guild],
            get_channel=Mock(return_value=target),
            application_info=AsyncMock(return_value=self.app),
        )

    async def test_private_channel_and_owner(self):
        self.assertEqual(await Gateway.verify(self.fake), 20)
        self.everyone.view_channel = True
        with self.assertRaises(BridgeError):
            await Gateway.verify(self.fake)
        self.assertEqual(await Gateway.verify(self.fake, allow_public_probe=True), 20)
        self.bot_perm.administrator = True
        with self.assertRaises(BridgeError):
            await Gateway.verify(self.fake, allow_public_probe=True)

    async def test_access_outside_channel_and_role_change(self):
        target = self.fake.get_channel(15)
        other = Obj(id=16, permissions_for=Mock(return_value=self.everyone))
        target.guild.channels.append(other)
        other.permissions_for.return_value = Obj(view_channel=True)
        with self.assertLogs("bridge.discord_io", level="WARNING") as logs:
            await Gateway.verify(self.fake)
        self.assertIn("16", str(logs.output))
        self.fake.failed = asyncio.Event()
        self.everyone.view_channel = True
        Gateway.recheck(self.fake)
        self.assertTrue(self.fake.failed.is_set())

    async def test_wrong_server_or_bot(self):
        for expected in [(5, 11, 15), (6, 10, 15)]:
            self.fake.expected = expected
            with self.assertRaises(BridgeError):
                await Gateway.verify(self.fake)

    async def test_shutdown(self):
        gateway = Gateway(5, 10, 15)
        self.addAsyncCleanup(gateway.close)
        gateway.route = Route(10, 15, 20, "only", Path.cwd())
        gateway.inbox = asyncio.Queue(maxsize=1)
        await gateway.on_guild_channel_update(
            Obj(overwrites={}), Obj(id=16, overwrites={"a": 1})
        )
        self.assertFalse(gateway.failed.is_set())
        await gateway.on_guild_channel_update(
            Obj(overwrites={}), Obj(id=15, overwrites={"a": 1})
        )
        self.assertTrue(gateway.failed.is_set())
        gateway.failed.clear()
        await gateway.on_disconnect()
        self.assertTrue(gateway.failed.is_set())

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

        bot = Gateway(5, 10, 15)
        bot.start = lambda *a, **kw: asyncio.Event().wait()
        bot.wait_until_ready = AsyncMock()
        bot.verify = AsyncMock(return_value=20)
        bot.card = AsyncMock(return_value=Obj(close=close))
        args = Obj(
            command="run",
            guild=10,
            channel=15,
            user=20,
            thread="only",
            project=Path.cwd(),
            approvals=True,
            endpoint="test",
        )
        with (
            patch("bridge.runtime.connected", connection),
            self.assertRaisesRegex(BridgeError, "shared thread closed"),
        ):
            await asyncio.wait_for(service(bot, "dummy", args, ":memory:", None), 2)
        self.assertTrue(closed.is_set())

    async def test_no_discord_session_for_different_owner(self):
        self.app.team = object()
        with self.assertRaises(BridgeError):
            await Gateway.verify(self.fake)

    async def test_existing_interactions_endpoint_allows_only_local_decisions(self):
        self.app.interactions_endpoint_url = "https://example.invalid/interaction"
        self.assertEqual(await Gateway.verify(self.fake), 20)
        with self.assertRaisesRegex(BridgeError, "Interactions Endpoint"):
            await Gateway.verify(self.fake, approvals=True)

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
