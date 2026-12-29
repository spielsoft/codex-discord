import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

from bridge.codex import BridgeError, Codex, socket
from bridge.decisions import Choice, Review
from bridge.discord_io import Binding, Card, DiscordDisconnected, Gateway
from bridge.runtime import pump
from bridge.session import COMMAND, Route, Session, claim, prompt
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response


def message(user=3, channel=2, guild=1, **kwargs):
    fields = {
        "id": 55,
        "author": Obj(id=user, bot=False),
        "channel": Obj(id=channel),
        "guild": Obj(id=guild) if guild else None,
        "content": "what is happening?",
        "attachments": [],
        "is_system": lambda: False,
        "webhook_id": None,
    }
    return Obj(**{**fields, **kwargs})


class Routing(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.server = AsyncMock()
        self.server.call.return_value = {"turn": {"id": "turn"}}
        self.out = AsyncMock()
        self.route = Route(1, 2, 3, "only", Path.cwd(), True)
        self.session = Session(
            self.route, self.server, self.out, self.db, asyncio.Event()
        )
        self.request = {
            "id": 0,
            "method": COMMAND,
            "params": {
                "threadId": "only",
                "turnId": "turn",
                "command": "git fetch",
                "cwd": "C:\\Lab",
                "environmentId": "local",
                "availableDecisions": ["accept", "acceptForSession", "cancel"],
            },
        }

    async def test_untrusted_sources_and_replay(self):
        for msg in [
            message(user=5),
            message(channel=5),
            message(guild=2),
            message(guild=None),
            message(author=Obj(id=3, bot=True)),
            message(webhook_id=3),
            message(is_system=lambda: True),
        ]:
            await self.session.submit(msg)
        self.server.call.assert_not_awaited()
        await self.session.submit(message())
        await self.session.submit(message())
        self.server.call.assert_awaited_once_with(
            "turn/start",
            threadId="only",
            clientUserMessageId="discord:55",
            input=[{"type": "text", "text": "what is happening?"}],
        )
        await self.session.submit(message(id=56))
        self.server.call.assert_awaited_with(
            "turn/steer",
            threadId="only",
            expectedTurnId="turn",
            clientUserMessageId="discord:56",
            input=[{"type": "text", "text": "what is happening?"}],
        )

    async def test_old_message_never_starts_a_turn(self):
        old = message(created_at=Obj(timestamp=lambda: 1))
        await self.session.submit(old)
        await self.session.submit(old)
        self.server.call.assert_not_called()
        self.out.say.assert_awaited_once()
        self.assertIn("late", self.out.say.await_args.args[0])

    async def test_prose_exceptions_apply_to_messages_only(self):
        text = "Use --api-key VALUE on the command line."
        target = Obj(send=AsyncMock())
        binding = Obj(
            target=target, failed=asyncio.Event(), gateway=Obj(ready=asyncio.Event())
        )
        binding.gateway.ready.set()
        await Binding.say(binding, text)
        target.send.assert_awaited_once_with(text, suppress_embeds=True)
        await self.session.submit(message(content=text))
        self.server.call.assert_awaited_once()
        mixed = text + "\npassword=x"
        await Binding.say(binding, mixed)
        self.assertNotIn("password=x", target.send.await_args.args[0])
        await self.session.submit(message(id=56, content=mixed))
        self.server.call.assert_awaited_once()
        self.assertIn("Potential credential", self.out.say.await_args.args[0])
        params = {**self.request["params"], "reason": text}
        self.assertFalse(prompt(COMMAND, params, True)[1])

    async def test_two_gateways_same_bot_filter_messages_and_approval_buttons(self):
        # Discord can deliver both channels' events to both connections.
        sessions = []
        for channel, thread in [(2, "only"), (4, "other")]:
            client = Gateway(9, state=Path.cwd())
            await client.on_ready()
            self.addAsyncCleanup(client.close)
            bot = client.channels[channel] = Binding(client, 1, channel)
            bot.route = Route(1, channel, 3, thread, Path.cwd(), True)
            bot.verify = AsyncMock(return_value=3)
            bot.inbox = asyncio.Queue()
            bot.target = Obj(
                send=AsyncMock(return_value=Obj(id=100 + channel, edit=AsyncMock()))
            )
            server = AsyncMock()
            server.call.return_value = {"turn": {"id": "turn"}}
            sessions.append(Session(bot.route, server, bot, self.db, bot.failed))
        for session in sessions:
            for channel in (4, 2):
                await session.output.gateway.on_message(
                    message(channel=channel, id=channel)
                )
            self.assertEqual(session.output.inbox.qsize(), 1)
            await session.submit(session.output.inbox.get_nowait())
            session.server.call.assert_awaited_once()
            self.assertEqual(
                session.server.call.await_args.kwargs["threadId"], session.route.thread
            )
            self.assertEqual(
                session.server.call.await_args.kwargs["clientUserMessageId"],
                f"discord:{session.route.channel}",
            )
            for thread in ("only", "other"):
                await session.event(
                    {
                        **self.request,
                        "params": {**self.request["params"], "threadId": thread},
                    }
                )
            session.output.target.send.assert_awaited_once()

        first, second = sessions
        click = Obj(
            user=Obj(id=3, bot=False),
            guild_id=1,
            channel_id=4,
            message=Obj(id=104),
            response=AsyncMock(),
            followup=AsyncMock(),
        )
        await first.cards[0].children[0].callback(click)
        first.server.respond.assert_not_awaited()
        first.failed.set()
        await first.clear_all("Stopped")
        await second.cards[0].children[0].callback(click)
        second.server.respond.assert_awaited_once_with(0, {"decision": "accept"})
        await second.clear_all("Resolved")
        await second.output.on_message(message(channel=4, id=10))
        await second.submit(second.output.inbox.get_nowait())
        self.assertEqual(second.server.call.await_args.kwargs["threadId"], "other")

    async def test_local_mirror_filters(self):
        self.session.active = "turn"

        async def put(key, thread="only", **fields):
            await self.session.event(
                {
                    "method": "item/completed",
                    "params": {
                        "threadId": thread,
                        "turnId": "turn",
                        "item": {"id": key, "type": "agentMessage", **fields},
                    },
                }
            )

        await put("a", phase="commentary", text="working")
        await put("b", type="commandExecution", text="hidden")
        await put(
            "c",
            type="userMessage",
            clientId="discord:55",
            content=[{"type": "text", "text": "echo"}],
        )
        await put(
            "d",
            thread="another",
            type="userMessage",
            content=[{"type": "text", "text": "other"}],
        )
        self.out.say.assert_not_awaited()
        await put("e", type="userMessage", content=[{"type": "text", "text": "hi"}])
        await put("e", type="userMessage", content=[])
        self.out.say.assert_awaited_once_with("**Local user**\nhi")
        await put("f", text="final", phase="final_answer")
        await put("g", text="hidden", phase="commentary")
        await put("h", text="draft", phase="partial_answer")
        done = {
            "method": "turn/completed",
            "params": {
                "threadId": "only",
                "turn": {"id": "turn", "status": "completed"},
            },
        }
        await self.session.event(done)
        await self.session.event(done)
        self.assertEqual(self.out.say.await_count, 2)
        self.out.say.assert_awaited_with("final")

    async def test_duplicate_and_stale_decision(self):
        self.session.active = "turn"
        card = Obj(sent=False, closed=False, close=AsyncMock())
        self.out.card.return_value = card
        await self.session.event(self.request)
        await self.session.event(self.request)
        self.out.card.assert_awaited_once()
        text, decide, review = self.out.card.await_args.args
        self.assertIn("git fetch", text)
        allow, deny = review.choices
        self.assertEqual(deny.result, {"decision": "cancel"})
        await self.session.submit(message(content="yes"))
        self.server.call.assert_not_awaited()
        self.server.respond.assert_not_awaited()
        self.assertFalse(await decide(card, "acceptForSession"))
        self.assertFalse(await decide(card, "decline"))
        self.assertFalse(await decide(Obj(sent=False), allow))
        self.assertTrue(await decide(card, allow))
        self.assertFalse(await decide(card, deny))
        self.server.respond.assert_awaited_once_with(0, {"decision": "accept"})
        await self.session.event(
            {
                "method": "serverRequest/resolved",
                "params": {"threadId": "only", "requestId": 0},
            }
        )
        card.close.assert_awaited_once()
        self.assertFalse(await decide(card, allow))

    async def test_revoke_before_first_discord_edit(self):
        self.session.active = "turn"
        first = Obj(sent=False, closed=False, close=AsyncMock())
        second = Obj(sent=False, closed=False, close=AsyncMock())
        self.out.card.side_effect = [first, second]
        await self.session.event(self.request)
        await self.session.event({**self.request, "id": 2})
        decide = self.out.card.await_args.args[1]
        allow = self.out.card.await_args.args[2].choices[0]
        self.session.failed.set()
        self.assertFalse(await decide(second, allow))
        self.session.failed.clear()

        async def edit(status):
            self.assertFalse(await decide(second, allow))

        first.close.side_effect = edit
        await self.session.clear_all("Stopped")
        self.server.respond.assert_not_awaited()

    async def test_local_only_requests(self):
        fields = self.request["params"]
        for change in (
            {"command": "TOKEN=abc"},
            {"command": "GH_TOKEN=example git fetch"},
            {"command": "tool --api-key example"},
            {"command": "MY_PASSWORD=example"},
            {"environmentId": "remote"},
            {"additionalPermissions": {"network": True}},
            {"availableDecisions": ["acceptForSession", "cancel"]},
            {"kind": "stdin"},
        ):
            self.assertFalse(prompt(COMMAND, {**fields, **change}, True)[1])
        self.assertFalse(prompt(COMMAND, fields, False)[1])
        self.assertFalse(prompt("item/fileChange/requestApproval", fields, True)[1])
        await self.session.event(
            {**self.request, "params": {**fields, "threadId": "other"}}
        )
        self.out.card.assert_not_awaited()

    async def test_button_identity_binding(self):
        decide = AsyncMock(return_value=True)
        review = Review(
            (
                Choice("Allow once", {"decision": "accept"}),
                Choice("Cancel turn", {"decision": "cancel"}),
            )
        )
        card = Card(self.route, "request", decide, review)
        card.message = Obj(id=21, edit=AsyncMock())

        def action(**overrides):
            fields = {
                "user": Obj(id=3, bot=False),
                "channel_id": 2,
                "guild_id": 1,
                "message": Obj(id=21),
                "response": AsyncMock(),
                "followup": AsyncMock(),
            }
            return Obj(**{**fields, **overrides})

        for attempt in [
            action(user=Obj(id=7, bot=False)),
            action(user=Obj(id=3, bot=True)),
            action(guild_id=5),
            action(channel_id=9),
            action(message=Obj(id=99)),
        ]:
            await card.choose(attempt, "accept")
            attempt.response.send_message.assert_awaited_once()
        decide.assert_not_awaited()
        await card.children[1].callback(action())
        decide.assert_awaited_once_with(card, review.choices[1])
        await card.close("Resolved")
        await card.children[0].callback(action())
        self.assertEqual(decide.await_count, 1)
        card.message.edit.assert_awaited_once_with(
            content="request\n**Resolved**", view=None
        )

    async def test_expiration(self):
        card = Card(
            self.route,
            "test",
            AsyncMock(),
            Review((Choice("Decline", {"decision": "decline"}),)),
        )
        card.message = Obj(id=21, edit=AsyncMock())
        await card.on_timeout()
        self.assertTrue(card.closed)
        card.decide.assert_not_awaited()

    async def test_failed_rpc_no_automatic_retry(self):
        self.server.call.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await self.session.submit(message())
        await self.session.submit(message())
        self.server.call.assert_awaited_once()
        self.out.say.assert_awaited_once()

    async def test_discord_failure_cannot_hide_uncertain_submission(self):
        self.server.call.side_effect = TimeoutError
        self.out.say.side_effect = DiscordDisconnected("Notification failed")
        with self.assertRaises(TimeoutError):
            await self.session.submit(message())
        self.server.call.assert_awaited_once()

    async def test_input_rejection_is_not_an_ambiguous_failure(self):
        async def reject(data):
            request = json.loads(data)
            error = {"code": code, "message": "private server detail"}
            client.pending[request["id"]].set_result({"error": error})

        client = self.session.server = Codex(Obj(send=reject))
        for code, active, message_id in ((-32600, "turn", 56), (-32602, None, 57)):
            self.session.active = active
            msg = message(id=message_id)
            await self.session.submit(msg)
            await self.session.submit(msg)
            self.assertEqual(self.session.active, active)
            text = self.out.say.await_args.args[0]
            self.assertIn("not submitted", text)
            self.assertNotIn("private server detail", text)
        self.assertEqual(client.sequence, 2)
        code = -32603
        with self.assertRaises(BridgeError):
            await self.session.submit(message())
        self.assertIn("unconfirmed", self.out.say.await_args.args[0])

    async def test_settings_changes_stop_only_the_affected_route(self):
        settings = {
            "cwd": str(self.route.project),
            "approvalPolicy": "on-request",
            "sandboxPolicy": {"type": "readOnly"},
        }

        async def update(thread, **changes):
            async def packets():
                yield json.dumps(
                    {
                        "method": "thread/settings/updated",
                        "params": {
                            "threadId": thread,
                            "threadSettings": settings | changes,
                        },
                    }
                )

            client = Codex(packets())
            with self.assertRaisesRegex(BridgeError, "disconnected"):
                await client.read()
            client.scope = (self.route.thread, self.route.project)
            await self.session.event(client.events.get_nowait())

        await update("other", approvalPolicy="never")
        await update("only")
        with self.assertRaisesRegex(BridgeError, "network"):
            await update(
                "only", sandboxPolicy={"type": "readOnly", "networkAccess": True}
            )
        with self.assertRaisesRegex(BridgeError, "sandboxed"):
            await update("only", approvalPolicy="never")
        with self.assertRaisesRegex(BridgeError, "sandboxed"):
            await update("only", sandboxPolicy={"type": "dangerFullAccess"})
        with self.assertRaisesRegex(BridgeError, "project changed"):
            await update("only", cwd=str(self.route.project.parent))

    async def test_gateway_split_and_filter(self):
        target = Obj(send=AsyncMock())
        fake = Obj(
            target=target, failed=asyncio.Event(), gateway=Obj(ready=asyncio.Event())
        )
        fake.gateway.ready.set()
        await Binding.say(fake, "a" * 1800)
        target.send.assert_awaited_once()
        await Binding.say(fake, "🌞" * 1800)
        self.assertEqual(target.send.await_count, 3)
        await Binding.say(fake, "password=oops")
        self.assertNotIn("oops", target.send.await_args.args[0])

    async def test_revoke_drops_queue_and_stops_multipart_delivery(self):
        failed = self.session.failed
        self.server.events = asyncio.Queue()
        self.server.events.put_nowait(message())
        failed.set()
        with self.assertRaises(BridgeError):
            await pump(self.session)
        self.server.call.assert_not_awaited()
        fake = Obj(
            target=Obj(send=AsyncMock()),
            failed=failed,
            gateway=Obj(ready=asyncio.Event()),
        )
        fake.gateway.ready.set()
        with self.assertRaises(BridgeError):
            await Binding.card(fake, "request", None, None)
        fake.target.send.assert_not_awaited()
        failed.clear()
        fake.target.send.side_effect = lambda *args, **kwargs: failed.set()
        with self.assertRaises(BridgeError):
            await Binding.say(fake, "a" * 3000)
        self.assertEqual(fake.target.send.await_count, 1)

    def test_receipt_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(Path(tmp) / "db")
            self.assertTrue(claim(db, 123))
            db.close()
            db = sqlite3.connect(Path(tmp) / "db")
            self.assertFalse(claim(db, 123))
            db.close()

    def test_no_remote_or_unsecured_websocket(self):
        client = socket("ws://127.0.0.1:9000", "test")
        redirect = InvalidStatus(
            Response(302, "Found", Headers({"Location": "ws://remote.invalid:8080/"}))
        )
        self.assertIsInstance(client.process_redirect(redirect), Exception)
        for address, key in (
            ("ws://0.0.0.0:8000", "x"),
            ("ws://127.0.0.1:8000", None),
            ("ws://other:90", "x"),
            ("unix://relative", None),
        ):
            with self.assertRaises(BridgeError):
                socket(address, key)
