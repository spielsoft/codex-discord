"""Routing policy for one verified thread. No Discord or OS dependencies."""

import json
import re
import sqlite3
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .codex import BridgeError, InputRejected, verify_settings


@dataclass(frozen=True)
class Route:
    guild: int
    channel: int
    user: int
    thread: str
    project: Path
    approvals: bool = False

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


COMMAND = "item/commandExecution/requestApproval"
_MARKER = (
    r"(?:authorization:|discord(?:app)?\.com/api/webhooks/|"
    r"(?:\b|_)(?:token|password|secret|api[-_]?key)['\"]?\s*[=:]|"
    r"\bsk-[\w-]{16,}|"
    # Scan each run only once. Commit to its first --, even for repeated dashes.
    r"(?<![\w-])(?:"
    r"(?>[\w-]*?--)(?:-|[\w-]+[-_])?(?:token|password|secret|api[-_]?key)\s+|"
    r"[\w-]{22,}\.[\w-]{5,}\.[\w-]{24,}))"
)
# Commands may pass even a literal placeholder as a credential. Only allow
# recognizable code and prose in messages, at the individual marker position.
_APPROVAL_SECRET = re.compile(_MARKER, re.IGNORECASE)
_EXAMPLE = (
    r"(?<=[(,])(?:token|password|secret|api_key):[ \t]*(?:str|bytes)[ \t]*\)"
    r"|(?-i:(?<=\bmax)_token)[ \t]*=[ \t]*[0-9]{1,7}(?=[.,;]?(?:\s|$))"
    r"|authorization:[ \t]+header[ \t]+(?:is|was|will|should)\b"
    r"|(?:token|password|secret|api[-_]?key):[ \t]+field[ \t]+(?:label|name)\b"
    r"|(?:(?<=\buse )|(?<=\bpass ))--api[-_]?key"
    r"[ \t]+(?-i:VALUE)(?=[.,;]?(?:\s|$))"
)
SECRET = re.compile(rf"(?!{_EXAMPLE}){_MARKER}", re.IGNORECASE)


def prompt(method, params, enabled):
    """Don't offer an approval for a truncated command or an unsupported scope."""
    command = params.get("command")
    cwd = params.get("cwd")
    if (
        method != COMMAND
        or params.get("kind", "command") != "command"
        or not command
        or not cwd
        or params.get("networkApprovalContext")
        or params.get("additionalPermissions")
        or params.get("environmentId") not in (None, "local")
    ):
        return "Codex needs a decision. Review the full request locally.", False
    fields = {"command": command, "directory": cwd, "reason": params.get("reason")}
    detail = json.dumps(fields, ensure_ascii=True, indent=2)
    if (
        any(_APPROVAL_SECRET.search(str(value)) for value in fields.values())
        or "`" in detail
        or len(detail) > 1600
    ):
        return "Codex needs a decision. Review the full request locally.", False
    options = params.get("availableDecisions")
    allow = enabled and (
        options is None
        or ("accept" in options and ("decline" in options or "cancel" in options))
    )
    title = "Command approval" if allow else "Command approval · decide locally"
    return f"**{title}**\n```json\n{detail}\n```", allow


class Session:
    def __init__(self, route, server, output, db, failed):
        self.route, self.server, self.output, self.db = route, server, output, db
        self.failed = failed
        self.active = None
        self.cards = {}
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
        if self.cards:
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
        if params.get("threadId") != self.route.thread:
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
        elif "id" in packet and (
            method.endswith("/requestApproval")
            or method in ("item/tool/requestUserInput", "mcpServer/elicitation/request")
        ):
            await self.request(packet["id"], method, params)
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
            if turn["id"] != self.active:
                return
            self.finished.append(self.active)
            self.active = None
            await self.clear_all("Turn ended")
            if turn["status"] == "interrupted":
                await self.output.say("Turn interrupted.")
            elif turn["status"] != "completed":
                await self.output.say("Turn did not complete. Check Codex locally.")
            elif self.final:
                await self.output.say(self.final)
            self.final = None

    async def request(self, key, method, params):
        if key in self.cards or params.get("turnId") in self.finished:
            return
        text, enabled = prompt(
            method,
            params,
            self.route.approvals
            and bool(self.active)
            and self.active == params.get("turnId"),
        )
        choices = params.get("availableDecisions")
        deny = "cancel" if choices and "decline" not in choices else "decline"

        async def decide(card, decision):
            if (
                self.failed.is_set()
                or self.cards.get(key) is not card
                or self.active != params.get("turnId")
                or decision not in ("accept", deny)
                or card.sent
            ):
                return False
            card.sent = True
            await self.server.answer(key, decision)
            return True

        self.cards[key] = await self.output.card(
            text, decide if enabled else None, deny
        )

    async def clear(self, key, status):
        card = self.cards.pop(key, None)
        if card:
            await card.close(status)

    async def clear_all(self, status):
        cards, self.cards = self.cards, {}
        for card in cards.values():
            await card.close(status)
