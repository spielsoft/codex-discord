"""Routing policy for one verified thread. No Discord or OS dependencies."""

import asyncio
import json
import sqlite3
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .approval_forms import forms, safe_url
from .approval_options import options
from .codex import BridgeError, Codex, InputRejected, verify_settings
from .decisions import (
    COMMAND,
    FILES,
    LEGACY,
    MCP,
    QUESTIONS,
    REQUESTS,
    Choice,
    Review,
    thread_id,
)
from .filters import SECRET, sensitive


@dataclass(frozen=True)
class Route:
    guild: int
    channel: int
    user: int
    thread: str
    project: Path
    approvals: bool = False
    extended: bool = False

    def permits(self, guild, channel, user):
        return (guild, channel, user) == (self.guild, self.channel, self.user)


def claim(db: sqlite3.Connection, message: int):
    # Record before submission. After a crash an uncertain send must not be retried.
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
        return (
            db.execute(
                "INSERT OR IGNORE INTO seen VALUES (?)", (str(message),)
            ).rowcount
            == 1
        )


def prompt(
    method,
    params,
    enabled,
    *,
    extended=False,
    changes=None,
    project=None,
    socket_path=None,
):
    """Review the exact wire values. Never render a secret or a partial patch."""
    local = "Codex needs a decision. Review the full request locally.", Review()
    if method not in REQUESTS or (method != COMMAND and not extended):
        return local
    form = None
    details = {"method": method, "params": params}
    if method in (MCP, QUESTIONS):
        choices, form = forms(method, params)
        if method == MCP and (
            params.get("mode") == "openai/userVerification"
            or (params.get("mode") == "url" and not safe_url(params.get("url")))
        ):
            # Do not send challenge data, authentication links or metadata.
            return (
                "MCP needs external verification. Review locally to accept.",
                Review(
                    tuple(
                        c
                        for c in choices
                        if c.result.get("action") in ("decline", "cancel")
                    )
                )
                if enabled
                else Review(),
            )
    else:
        choices = options(
            method, params, changes, extended, project=project, socket_path=socket_path
        )
        if method == FILES:
            details["changes"] = changes
    if not (choices or form) or sensitive(details):
        return local
    review = Review(tuple(choices), form) if enabled else Review()
    title = "Codex operator decision" if review else "Codex decision · decide locally"
    # Keep code fences intact without changing the decoded JSON.
    detail = json.dumps(details, ensure_ascii=True, indent=2).replace(
        chr(96), r"\u0060"
    )
    return f"**{title}**\n```json\n{detail}\n```", review


@dataclass
class Pending:
    packet: dict
    turn: str | None
    blocking: bool
    sent: bool = False


class Session:
    def __init__(self, route, server, output, db, failed):
        self.route, self.server, self.output, self.db = route, server, output, db
        self.failed = failed
        self.active = None
        self.cards = {}
        self.pending = {}
        self.final = None
        self.finished = deque(maxlen=128)
        self.items = deque(maxlen=2048)

    async def submit(self, message):
        if not self.route.permits(
            message.guild.id if message.guild else None,
            message.channel.id,
            message.author.id,
        ):
            return
        if message.author.bot or message.webhook_id or message.is_system():
            return
        if not claim(self.db, message.id):
            return
        created = getattr(message, "created_at", None)
        if created is not None and time.time() - created.timestamp() > 120:
            await self.output.say(
                "Message arrived late. Nothing submitted; please resend."
            )
            return
        if message.attachments or not message.content.strip():
            await self.output.say("Text only. Nothing was submitted.")
            return
        if SECRET.search(message.content):
            await self.output.say(
                "Potential credential in input. Nothing was submitted."
            )
            return
        if message.content.strip() == "!pending" and self.route.approvals:
            await self.refresh()
            return
        if any(request.blocking for request in self.pending.values()):
            await self.output.say(
                "A request is pending. Resolve it first, then resend your message."
            )
            return
        params = {
            "threadId": self.route.thread,
            "clientUserMessageId": f"discord:{message.id}",
            "input": [{"type": "text", "text": message.content}],
        }
        # A Gateway loss can cancel this task during the RPC or its warning.
        self.output.unconfirmed = True
        try:
            if self.active:
                await self.server.call(
                    "turn/steer", expectedTurnId=self.active, **params
                )
            else:
                result = await self.server.call("turn/start", **params)
                self.active = result["turn"]["id"]
            self.output.unconfirmed = False
        except InputRejected as exc:
            self.output.unconfirmed = False
            # A queued turn/completed still owns the final reply. Never replay.
            await self.output.say(str(exc))
        except (TimeoutError, BridgeError, ConnectionError):
            # A failed warning must not turn an uncertain RPC into a reconnect.
            with suppress(BridgeError):
                await self.output.say(
                    "Delivery unconfirmed. Check the local chat before retrying."
                )
            raise

    async def event(self, packet):
        params = packet.get("params", {})
        if thread_id(packet) != self.route.thread:
            return
        method = packet["method"]
        if method in ("thread/closed", "thread/archived"):
            raise BridgeError("The shared thread closed.")
        if method == "thread/settings/updated":
            # A notification can be queued before attach sets the reader's scope.
            verify_settings(params["threadSettings"], self.route.project)
        elif method == "serverRequest/resolved":
            await self.clear(params["requestId"], "Resolved in Codex")
        elif method == "turn/started":
            self.active = params["turn"]["id"]
        elif "id" in packet and method in REQUESTS:
            await self.request(packet)
        elif method in ("item/fileChange/patchUpdated", "item/started"):
            item_id = params.get("itemId") or params.get("item", {}).get("id")
            for key, request in list(self.pending.items()):
                original = request.packet
                if (
                    original["method"] == FILES
                    and original["params"].get("itemId") == item_id
                    and request.turn == params.get("turnId")
                    and not request.sent
                ):
                    await self.present(key, request)
        elif method == "item/completed" and params.get("turnId") == self.active:
            item = params["item"]
            if (
                item["type"] not in ("userMessage", "agentMessage")
                or item["id"] in self.items
            ):
                return
            self.items.append(item["id"])
            if item["type"] == "userMessage":
                if not (item.get("clientId") or "").startswith("discord:"):
                    text = "\n".join(
                        i["text"] for i in item["content"] if i["type"] == "text"
                    )
                    if text:
                        await self.output.say("**Local user**\n" + text)
            elif item.get("phase") in ("final_answer", None):
                self.final = item["text"]
        elif method == "turn/completed":
            turn = params["turn"]
            self.finished.append(turn["id"])
            for key, request in list(self.pending.items()):
                if request.turn == turn["id"]:
                    await self.clear(key, "Turn ended")
            if turn["id"] != self.active:
                return
            self.active = None
            if turn["status"] == "interrupted":
                await self.output.say("Turn interrupted.")
            elif turn["status"] != "completed":
                await self.output.say("Turn did not complete. Check Codex locally.")
            elif self.final:
                await self.output.say(self.final)
            self.final = None

    async def request(self, packet):
        key, method, params = packet["id"], packet["method"], packet["params"]
        if type(key) not in (int, str):
            return
        turn = self.active if method in LEGACY else params.get("turnId")
        if turn in self.finished:
            return
        prior = self.pending.get(key)
        if prior:
            if prior.packet != packet:
                raise BridgeError("Conflicting Codex request IDs. Reattach the route.")
            return
        blocking = method != QUESTIONS or params.get("isBlocking") is not False
        request = self.pending[key] = Pending(packet, turn, blocking)
        await self.present(key, request)

    async def refresh(self):
        if not self.pending:
            await self.output.say("No pending requests on this route.")
        for key, request in list(self.pending.items()):
            if request.sent:
                await self.output.say(
                    "A decision was already sent. Waiting for Codex resolution. No retry."
                )
            else:
                await self.present(key, request)

    async def present(self, key, request):
        packet = request.packet
        method, params = packet["method"], packet["params"]
        standalone = method == MCP and request.turn is None
        server = self.server if isinstance(self.server, Codex) else None
        changes = None
        if method == FILES and self.route.extended and server:
            changes = await server.patch_for(packet)

        def valid():
            return (
                not request.sent
                and not self.failed.is_set()
                and self.pending.get(key) is request
                and (standalone or (bool(request.turn) and request.turn == self.active))
                and (not server or server.current(packet, changes))
            )

        old = self.cards.pop(key, None)
        if old:
            await old.close("Replaced by an updated review.")
        if server and server.requests.get(key) is not packet:
            return
        text, review = prompt(
            method,
            params,
            self.route.approvals and valid(),
            extended=self.route.extended,
            changes=changes,
            project=self.route.project,
            socket_path=server.socket_path if server else None,
        )

        async def decide(card, decision):
            if not valid() or self.cards.get(key) is not card or card.closed:
                return False
            if isinstance(decision, Choice) and any(
                decision is c for c in review.choices
            ):
                # A local path or link can change while the owner reviews it.
                if method not in (MCP, QUESTIONS) and decision not in options(
                    method,
                    params,
                    changes,
                    self.route.extended,
                    project=self.route.project,
                    socket_path=server.socket_path if server else None,
                ):
                    return False
                result = decision.result
            elif review.form and isinstance(decision, dict):
                result = review.form.encode(decision)
            else:
                return False
            request.sent = card.sent = True
            async with asyncio.timeout(15):
                await self.server.respond(key, result)
            return True

        self.cards[key] = await self.output.card(
            text, decide if review else None, review
        )

    async def clear(self, key, status):
        self.pending.pop(key, None)
        card = self.cards.pop(key, None)
        if card:
            await card.close(status)

    async def clear_all(self, status):
        self.pending.clear()
        cards, self.cards = self.cards, {}
        for card in cards.values():
            await card.close(status)
