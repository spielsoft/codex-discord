"""Service lifetime and isolation. One session handles all input in arrival order."""

import asyncio
import sqlite3
from contextlib import closing

from .codex import BridgeError, connected
from .session import Route, Session


async def pump(session):
    while True:
        item = await session.server.events.get()
        if session.failed is not None and session.failed.is_set():
            raise BridgeError("Discord route unavailable. Check the channel locally.")
        if isinstance(item, dict):
            await session.event(item)
        else:
            await session.submit(item)


async def run_route(bot, route, endpoint, bearer, state):
    async with connected(endpoint, bearer) as (server, reader):
        with closing(sqlite3.connect(state)) as db:
            session = Session(route, server, bot, db, bot.failed)
            session.active = await server.attach(route.thread, route.project)
            if reader.done():
                await reader
            bot.route = route
            bot.inbox = server.events
            print(
                f"Sharing thread {route.thread} in channel {route.channel} with user {route.user}.",
                flush=True,
            )
            worker = asyncio.create_task(pump(session))
            try:
                done, _ = await asyncio.wait(
                    [reader, worker], return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    task.result()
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
        if message.channel.id == bot.target.id and message.author.id == bot.user.id:
            queue.put_nowait(message.id)
        return False

    waiter = asyncio.create_task(bot.wait_for("message", check=check))
    try:
        await asyncio.sleep(0)
        if bot.failed.is_set():
            raise BridgeError("Discord connection lost before verification.")
        sent = await bot.target.send(
            "Discord Gateway check · isolated test, no Codex session connected."
        )
        async with asyncio.timeout(15):
            while await queue.get() != sent.id:
                pass
        print(f"Discord send and Gateway receipt verified. Message ID {sent.id}")
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)


async def service(bot, token, args, state, bearer):
    async def connected_work():
        async with asyncio.timeout(45):
            await bot.wait_until_ready()
            owner = await bot.verify(
                allow_public_probe=args.command == "probe",
                approvals=args.command == "run" and args.approvals,
            )
        if args.command == "probe":
            await probe(bot)
            return
        if owner != args.user:
            raise BridgeError(
                "The specified user must be the Discord application owner."
            )
        route = Route(
            args.guild,
            args.channel,
            args.user,
            args.thread,
            args.project,
            args.approvals,
        )
        await run_route(bot, route, args.endpoint, bearer, state)

    async with bot:
        tasks = [
            asyncio.create_task(bot.start(token, reconnect=False)),
            asyncio.create_task(connected_work()),
            asyncio.create_task(bot.failed.wait()),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            if tasks[1] not in done:
                raise BridgeError(
                    "Gateway disconnected or overloaded. Check locally before restarting."
                )
        finally:
            bot.failed.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
