"""Exercise Discord view callbacks through to the JSON-RPC wire with stand-ins."""

import asyncio
import json
import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

from bridge.codex import Codex
from bridge.decisions import COMMAND, FILES, LEGACY, MCP, QUESTIONS
from bridge.discord_io import Binding, DiscordDisconnected, Gateway
from bridge.session import Route, Session, prompt


def click(card, user=3):
    return Obj(
        message=card.message,
        user=Obj(id=user, bot=False),
        guild_id=1,
        channel_id=2,
        response=AsyncMock(),
        followup=AsyncMock(),
    )


def message(text, user=3, id=11):
    return Obj(
        id=id,
        author=Obj(id=user, bot=False),
        guild=Obj(id=1),
        channel=Obj(id=2),
        content=text,
        attachments=[],
        webhook_id=None,
        is_system=lambda: False,
    )


def control(card, name):
    return next(
        item for item in card.children if getattr(item, "label", "").startswith(name)
    )


class Remote(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        gw = Gateway(10, state=Path.cwd())
        self.addAsyncCleanup(gw.close)
        await gw.on_ready()
        self.bot = gw.channels[2] = Binding(gw, 1, 2)
        self.bot.verify = AsyncMock(return_value=3)
        self.bot.route = Route(1, 2, 3, "t", Path.cwd(), True, True)
        self.delivery = []

        async def send(text, **kwargs):
            self.delivery.append((text, kwargs.get("view")))
            return Obj(id=len(self.delivery), edit=AsyncMock())

        self.bot.target = Obj(send=AsyncMock(side_effect=send))
        self.wire = AsyncMock()
        self.server = Codex(Obj(send=self.wire))
        self.server.scope = ("t", Path.cwd())
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.session = Session(
            self.bot.route, self.server, self.bot, db, self.bot.failed
        )
        self.session.active = "a"
        self.addAsyncCleanup(self.session.clear_all, "done")

    async def event(self, method, key=None, **params):
        pkt = {"method": method, "params": {"threadId": "t", "turnId": "a", **params}}
        if key is not None:
            pkt["id"] = key
        self.server.track(pkt)
        await self.session.event(pkt)
        return self.session.cards.get(key)

    async def command(self, key=0, **params):
        return await self.event(
            COMMAND, key, cwd=str(Path.cwd()), **{"command": "echo ok", **params}
        )

    def check_reply(self, key, result):
        self.wire.assert_awaited_once()
        self.assertEqual(
            json.loads(self.wire.await_args.args[0]), {"id": key, "result": result}
        )

    async def test_concurrent_replay_expiry_and_resolution(self):
        old = await self.command()
        self.assertIs(old, await self.command())
        other = await self.command("0")
        await old.on_timeout()
        await self.session.submit(message("!pending", user=8))
        self.assertIs(self.session.cards[0], old)
        await self.session.submit(message("!pending"))
        fresh = self.session.cards[0]
        self.assertIsNot(old, fresh)
        self.assertTrue(other.closed)
        await control(old, "Allow once").callback(click(old))
        pending = self.session.cards["0"]
        # Resolution has reached the reader but Discord hasn't drained the queue.
        resolved = {
            "method": "serverRequest/resolved",
            "params": {"threadId": "t", "requestId": "0"},
        }
        self.server.track(resolved)
        await control(pending, "Allow once").callback(click(pending))
        self.wire.assert_not_awaited()
        await self.session.event(resolved)
        self.assertTrue(pending.closed)
        action = control(fresh, "Allow once")
        await asyncio.gather(
            action.callback(click(fresh)), action.callback(click(fresh))
        )
        await self.session.submit(message("!pending", id=12))
        self.check_reply(0, {"decision": "accept"})
        self.assertIs(self.session.cards[0], fresh)

    async def test_session_requires_new_confirmation_and_owner_recheck(self):
        card = await self.command(availableDecisions=["acceptForSession", "decline"])
        choice = control(card, "Allow for session")
        await choice.callback(click(card))
        await choice.callback(click(card))
        await control(card, "Confirm").callback(click(card, user=4))
        self.wire.assert_not_awaited()
        await control(card, "Confirm").callback(click(card))
        self.bot.verify.assert_awaited_once_with(approvals=True)
        self.check_reply(0, {"decision": "acceptForSession"})

    async def test_owner_changed(self):
        card = await self.command()
        self.bot.verify.return_value = 5
        await control(card, "Allow once").callback(click(card))
        self.assertTrue(self.bot.failed.is_set())
        self.wire.assert_not_awaited()

    async def test_uncertain_delivery_not_retried(self):
        card = await self.command()
        self.wire.side_effect = OSError("private")
        action = control(card, "Allow once")
        interaction = click(card)
        await action.callback(interaction)
        self.assertNotIn("private", str(interaction.followup.send.await_args))
        await self.session.submit(message("!pending"))
        await action.callback(click(card))
        self.wire.assert_awaited_once()

    async def test_nonblocking_select_then_modal(self):
        question = {
            "header": "Setting",
            "question": "Which setting?",
            "id": "s",
            "options": [{"label": str(i), "description": "units"} for i in range(26)],
        }
        card = await self.event(
            QUESTIONS,
            3,
            questions=[question, dict(question, id="notes", options=None)],
            isBlocking=False,
        )
        self.server.call = AsyncMock()
        await self.session.submit(message("please wait"))
        self.server.call.assert_awaited_once()
        await control(card, "Answer").callback(click(card))
        await control(card, "More options").callback(click(card))
        select = card.children[0]
        select._values = ["25"]
        await select.callback(click(card))
        interaction = click(card)
        await control(card, "Enter").callback(interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        modal.value._value = "first\nsecond"
        await modal.on_submit(click(card, user=77))
        self.assertNotIn("notes", card.values)
        await modal.on_submit(click(card))
        self.wire.assert_not_awaited()
        await control(card, "Submit").callback(click(card))
        self.check_reply(
            3,
            {
                "answers": {
                    "s": {"answers": ["25"]},
                    "notes": {"answers": ["first\nsecond"]},
                }
            },
        )

    async def test_turnless_mcp_survives_other_turn(self):
        card = await self.event(
            MCP,
            "m",
            turnId=None,
            mode="form",
            message="Choose",
            requestedSchema={
                "type": "object",
                "properties": {"record": {"type": "boolean"}},
            },
        )
        await self.event("turn/completed", turn={"id": "a", "status": "completed"})
        await control(card, "Answer").callback(click(card))
        select = card.children[0]
        select._values = ["1"]
        await select.callback(click(card))
        await control(card, "Submit").callback(click(card))
        self.check_reply("m", {"action": "accept", "content": {"record": False}})

    async def test_patch_recovered_then_changed(self):
        change = {"path": "edit.txt", "kind": {"type": "add"}, "diff": "original"}
        self.server.call = AsyncMock(
            return_value={
                "data": [
                    {
                        "turnId": "a",
                        "item": {
                            "type": "fileChange",
                            "id": "file",
                            "changes": [change],
                        },
                    }
                ]
            }
        )
        old = await self.event(FILES, 2, itemId="file")
        self.assertIn("original", old.text)
        update = {
            "method": "item/fileChange/patchUpdated",
            "params": {
                "threadId": "t",
                "turnId": "a",
                "itemId": "file",
                "changes": [dict(change, diff="amended")],
            },
        }
        self.server.track(update)
        await control(old, "Allow once").callback(click(old))
        self.wire.assert_not_awaited()
        await self.session.event(update)
        fresh = self.session.cards[2]
        self.assertTrue(old.closed)
        self.assertIn("amended", fresh.text)
        with patch("bridge.approval_options._target", side_effect=ValueError):
            await control(fresh, "Allow once").callback(click(fresh))
        self.wire.assert_not_awaited()
        await control(fresh, "Allow once").callback(click(fresh))
        self.check_reply(2, {"decision": "accept"})

    async def test_long_review_and_partial_send(self):
        command = "echo " + (chr(96) * 3 + "@everyone \n\U0001f30d") * 350
        card = await self.command(command=command)
        parts = self.delivery[:-1]
        self.assertTrue(all(not view and len(text) < 2000 for text, view in parts))
        fence = chr(96) * 3
        full = "".join(
            text.split(fence + "json\n")[1].removesuffix("\n" + fence)
            for text, _ in parts
        )
        self.assertEqual(json.loads(full)["params"]["command"], command)
        self.assertIs(self.delivery[-1][1], card)
        self.bot.target.send = AsyncMock(side_effect=[Obj(), OSError("down")])
        with self.assertRaises(DiscordDisconnected):
            await self.command(2, command=command)
        self.assertNotIn(2, self.session.cards)
        self.assertTrue(
            all("view" not in c.kwargs for c in self.bot.target.send.await_args_list)
        )

    async def test_confidential_material_stays_local(self):
        secret = "sensitive-fixture"
        await self.command(command="x" * 4000 + " --token " + secret)
        await self.event(
            QUESTIONS,
            1,
            questions=[
                {"id": "q", "header": "Test", "question": secret, "isSecret": True}
            ],
        )
        self.assertTrue(
            all(not view and secret not in text for text, view in self.delivery)
        )
        text, review = prompt(
            LEGACY[0],
            {
                "conversationId": "t",
                "callId": "q",
                "command": ["tool", "--token", secret],
                "cwd": str(Path.cwd()),
            },
            True,
            extended=True,
        )
        self.assertFalse(review)
        self.assertNotIn(secret, text)
