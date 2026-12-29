"""One event loop per Codex endpoint, one Discord connection per bot."""

import asyncio
import os
import secrets
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import dataclass

import aiohttp
import discord

from .codex import BridgeError, CodexDisconnected
from .discord_io import Binding, DiscordDisconnected, Gateway
from .runtime import probe, run_route
from .session import Route
from .storage import check_bot_token, reserve


@dataclass(frozen=True)
class Pairing:
    bot: int
    shared: bool
    route: Route

    @classmethod
    def from_args(cls, args):
        return cls(
            args.bot,
            args.share_bot,
            Route(
                args.guild,
                args.channel,
                args.user,
                args.thread,
                args.project,
                args.approvals or args.all_approvals,
                args.all_approvals,
            ),
        )

    def describe(self):
        r = self.route
        mode = "shared" if self.shared else "dedicated"
        approvals = "extended" if r.extended else "one-time" if r.approvals else "local"
        return (
            f"thread {r.thread}, bot {self.bot} ({mode}), server {r.guild}, "
            f"channel {r.channel}, owner {r.user}, approvals {approvals}"
        )


class Link:
    def __init__(self, bot_id, state, token):
        self.bot = Gateway(bot_id, state=state)
        self.token = token
        self.task = asyncio.create_task(self.connect())

    async def connect(self):
        try:
            async with self.bot:
                await self.bot.start(self.token, reconnect=False)
        except BridgeError as exc:
            self.bot.login_error = str(exc)
        except sqlite3.Error:
            self.bot.login_error = (
                "Cannot access the local Discord login database. "
                "Check write access to .codex-discord-bridge."
            )
        except (
            discord.LoginFailure,
            discord.PrivilegedIntentsRequired,
            discord.ConnectionClosed,
            discord.HTTPException,
        ) as exc:
            # With reconnect=False, discord.py can raise a raw gateway close code.
            code = getattr(exc, "code", None)
            status = getattr(exc, "status", None)
            if isinstance(exc, discord.LoginFailure) or code == 4004 or status == 401:
                self.bot.login_error = (
                    "Discord rejected the bot token. Check that the pasted or saved "
                    "value is the current bot token for this application."
                )
            elif isinstance(exc, discord.PrivilegedIntentsRequired) or code == 4014:
                self.bot.login_error = (
                    "Enable Message Content Intent on the Discord bot."
                )
            elif status == 403:
                self.bot.login_error = (
                    "Discord denied login. Check bot access and network restrictions."
                )
        finally:
            self.bot.disconnect_routes()

    async def close(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


async def guarded(binding, work):
    """Revoke callbacks before cancelling work, including during route removal."""
    task = asyncio.create_task(work)
    failure = asyncio.create_task(binding.failed.wait())
    try:
        await asyncio.wait([task, failure], return_when=asyncio.FIRST_COMPLETED)
        if binding.unconfirmed:
            raise BridgeError(
                "Delivery unconfirmed. Check the local chat before retrying."
            )
        if binding.failure_reason:
            raise BridgeError(binding.failure_reason)
        if task.done():
            return task.result()
        if binding.gateway.login_error:
            raise BridgeError(binding.gateway.login_error)
        if binding.disconnected:
            raise DiscordDisconnected(
                "Discord disconnected. Check network access and Discord availability."
            )
        raise BridgeError("Discord channel permissions changed or queue full.")
    finally:
        binding.failed.set()
        for t in (task, failure):
            t.cancel()
        await asyncio.gather(task, failure, return_exceptions=True)


@dataclass
class Registration:
    pairing: Pairing
    ready: asyncio.Future
    phase: str = "connecting"
    task: asyncio.Task | None = None
    binding: Binding | None = None
    retries: int = 0
    snapshot: dict | None = None
    error: BridgeError | None = None

    @property
    def status(self):
        if (
            self.phase == "live"
            and self.binding
            and not self.binding.gateway.ready.is_set()
        ):
            return "suspended"
        return self.phase


class Hub:
    def __init__(self, state, endpoint, bearer):
        self.state, self.endpoint, self.bearer = state, endpoint, bearer
        self.links = {}
        self.routes = {}
        self.last_error = None
        self.idle = asyncio.Event()
        self.idle.set()

    @asynccontextmanager
    async def bind(self, args, token):
        check_bot_token(token)
        link = self.links.get(args.bot)
        if link is None or link.bot.disconnected.is_set():
            link = self.links[args.bot] = Link(args.bot, self.state, token)
        elif not secrets.compare_digest(link.token.encode(), token.encode()):
            raise BridgeError(
                "Bot already connected with a different credential. No changes made."
            )
        bot = link.bot
        binding = Binding(bot, args.guild, args.channel)
        bot.channels[args.channel] = binding
        try:
            yield binding
        finally:
            binding.failed.set()
            del bot.channels[args.channel]
            if not bot.channels:
                if self.links.get(args.bot) is link:
                    del self.links[args.bot]
                await link.close()

    async def verify(self, binding, args):
        try:
            async with asyncio.timeout(45):
                await binding.gateway.ready.wait()
                owner = await binding.verify(
                    allow_public_probe=args.command == "probe",
                    approvals=args.command == "run"
                    and (args.approvals or args.all_approvals),
                )
        except TimeoutError:
            raise BridgeError(
                "Discord verification timed out. Check Gateway connectivity and retry."
            ) from None
        if args.command == "run" and owner != args.user:
            raise BridgeError(
                "The specified user must be the Discord application owner."
            )

    async def probe(self, args, token):
        with reserve(
            self.state, args.bot, args.channel, None, share_bot=args.share_bot
        ):
            async with self.bind(args, token) as binding:

                async def check():
                    await self.verify(binding, args)
                    try:
                        message_id = await probe(binding)
                    except (discord.Forbidden, discord.NotFound):
                        raise BridgeError(
                            "Discord denied access to the probe channel. Check its "
                            "ID and the bot's View Channel and Send Messages permissions."
                        ) from None
                    except (aiohttp.ClientError, OSError, discord.HTTPException):
                        raise BridgeError(
                            "Probe delivery unconfirmed. Check the Discord channel "
                            "and network connection before retrying."
                        ) from None
                    return binding.report(
                        f"Verified Discord sender {binding.sender!a} (bot {args.bot}) "
                        f"in channel {args.channel}. Message ID {message_id}"
                    )

                return await guarded(binding, check())

    async def attach(self, args, token):
        pair = Pairing.from_args(args)
        existing = self.routes.get(args.thread)
        if existing:
            if existing.pairing != pair:
                raise BridgeError(
                    "Thread already reserved with different settings. "
                    "Use status to inspect it; nothing changed."
                )
            await asyncio.shield(existing.ready)
            return f"Already registered ({existing.status}): {pair.describe()}"
        reg = Registration(pair, asyncio.get_running_loop().create_future())
        self.routes[args.thread] = reg
        self.idle.clear()
        reg.task = asyncio.create_task(self.supervise(reg, args, token))
        reg.task.add_done_callback(lambda _: self.retire(reg))
        try:
            return await asyncio.shield(reg.ready)
        except asyncio.CancelledError:
            if self.routes.get(args.thread) is reg:
                await self.stop(args.thread)
            raise

    def retire(self, reg):
        # A stop can cancel the task before its first line even runs.
        thread = reg.pairing.route.thread
        if self.routes.get(thread) is not reg:
            return
        if not reg.ready.done():
            reg.ready.set_exception(BridgeError("Connection cancelled."))
        self.routes.pop(thread)
        if not self.routes:
            self.last_error = reg.error
            self.idle.set()

    async def supervise(self, reg, args, token):
        pair = reg.pairing
        try:
            with reserve(
                self.state,
                args.bot,
                args.channel,
                args.thread,
                share_bot=args.share_bot,
            ):
                while True:
                    async with self.bind(args, token) as binding:
                        reg.binding = binding
                        try:
                            await guarded(binding, self.share(binding, args, reg))
                            return
                        except (DiscordDisconnected, CodexDisconnected):
                            if not reg.ready.done() or reg.retries >= 3:
                                raise
                    # Never retry a submission, permission change or failed Codex RPC.
                    # Both transports require fresh identity, channel and thread checks.
                    reg.phase = "reconnecting"
                    print(f"Reconnecting: {pair.describe()}", flush=True)
                    reg.retries += 1
                    await asyncio.sleep(2**reg.retries)
        except Exception as exc:  # noqa: BLE001 - contain each route and redact library errors
            error = (
                exc
                if isinstance(exc, BridgeError)
                else BridgeError(
                    f"Connection failed ({type(exc).__name__}). Check credentials and server."
                )
            )
            if not reg.ready.done():
                reg.ready.set_exception(error)
            else:
                reg.error = error
                print(f"Stopped {pair.describe()}: {error}", flush=True)

    async def share(self, binding, args, reg):
        binding.snapshot = reg.snapshot
        await self.verify(binding, args)
        reg.snapshot = binding.snapshot

        def started():
            reg.phase = "live"
            reg.retries = 0
            message = binding.report(
                f"Sharing {reg.pairing.describe()} as {binding.sender!a}"
            )
            if not reg.ready.done():
                reg.ready.set_result(message)
            else:
                print(message, flush=True)

        await run_route(
            binding,
            reg.pairing.route,
            self.endpoint,
            self.bearer,
            self.state / "messages.sqlite3",
            started,
        )

    async def stop(self, thread):
        reg = self.routes.get(thread)
        if not reg:
            return f"Thread {thread} is not registered."
        if reg.phase != "stopping":
            reg.phase = "stopping"
            if reg.binding:
                reg.binding.failed.set()
            reg.task.cancel()
        await asyncio.shield(asyncio.gather(reg.task, return_exceptions=True))
        return f"Stopped thread {thread}."

    def status(self):
        lines = [
            (
                f"Bridge PID {os.getpid()}: {len(self.routes)} route(s), "
                f"{len(self.links)} bot connection(s)."
            )
        ]
        lines.extend(
            f"{r.status}: {r.pairing.describe()}" for r in self.routes.values()
        )
        return "\n".join(lines)

    async def close(self):
        await asyncio.gather(*(self.stop(t) for t in list(self.routes)))
