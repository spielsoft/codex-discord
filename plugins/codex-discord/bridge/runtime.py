"""Service lifetime and isolation. One session handles all input in arrival order."""

import asyncio
import sqlite3
from contextlib import closing

from .codex import BridgeError, connected
from .session import Session


async def pump(session, online=None):
    while True:
        item = await session.server.events.get()
        if online is not None:
            while not online.is_set():
                await online.wait()
        if session.failed.is_set():
            raise BridgeError("Discord route unavailable. Check the channel locally.")
        if isinstance(item, dict):
            await session.event(item)
        else:
            await session.submit(item)


async def run_route(bot, route, endpoint, bearer, state, started):
    def reader_failed(error):
        if not bot.failed.is_set():
            bot.failure_reason = (
                str(error)
                if isinstance(error, BridgeError)
                else "Codex connection failed. Check the local session."
            )
            bot.failed.set()

    async with connected(endpoint, bearer) as (server, reader):
        server.on_failure = reader_failed
        with closing(sqlite3.connect(state)) as db:
            session = Session(route, server, bot, db, bot.failed)
            session.active = await server.attach(route.thread, route.project)
            if reader.done():
                await reader
            bot.route = route
            bot.inbox = server.events
            if bot.failed.is_set():
                raise BridgeError("Discord unavailable while attaching the thread.")
            started()
            worker = asyncio.create_task(pump(session, bot.gateway.ready))
            try:
                done, _ = await asyncio.wait(
                    [reader, worker], return_when=asyncio.FIRST_COMPLETED
                )
                if reader in done:
                    reader.result()
                if worker in done:
                    worker.result()
            finally:
                session.active = None
                bot.inbox = None
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                await session.clear_all("Bridge stopped. Check locally.")


async def probe(bot):
    # Own messages are never eligible for a turn. No chat history or owner impersonation.
    queue = asyncio.Queue()

    def check(message):
        if (
            message.channel.id == bot.target.id
            and message.author.id == bot.gateway.user.id
        ):
            queue.put_nowait(message.id)
        return False

    waiter = asyncio.create_task(bot.gateway.wait_for("message", check=check))
    try:
        await asyncio.sleep(0)
        if bot.failed.is_set():
            raise BridgeError("Discord connection lost before verification.")
        sent = await bot.target.send(
            "Discord Gateway check · isolated test, no Codex session connected."
        )
        async with asyncio.timeout(15):
            while True:
                if await queue.get() == sent.id:
                    return sent.id
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
