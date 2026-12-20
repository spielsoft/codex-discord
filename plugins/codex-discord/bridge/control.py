"""Local bridge discovery. One authenticated JSON request per loopback connection."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager

from .codex import BridgeError
from .storage import read, store


@contextmanager
def election(state, endpoint):
    """Only a holder of the OS-backed lease may publish or retire this endpoint."""
    key = hashlib.sha256(endpoint.encode()).hexdigest()
    record = state / f"manager-{key}.json"
    with closing(sqlite3.connect(state / f"manager-{key}.lock", timeout=0)) as db:
        try:
            # Only the single writer reservation matters. EXCLUSIVE can fail
            # on a competing launch's transient read even when no owner exists.
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            yield record, False
            return
        # Stale metadata after a crash cannot be used to elect another owner.
        record.unlink(missing_ok=True)
        try:
            yield record, True
        finally:
            record.unlink(missing_ok=True)


def sign(key, data):
    return hmac.digest(key, data, "sha256")


async def receive(reader, writer, key):
    # Authenticate the owner before the CLI supplies any in-memory credential.
    nonce = await reader.readexactly(32)
    challenge = secrets.token_bytes(32)
    writer.write(challenge + sign(key, b"server" + nonce + challenge))
    await writer.drain()
    proof = await reader.readexactly(32)
    data = await reader.readline()
    if not hmac.compare_digest(proof, sign(key, b"client" + challenge + data)):
        raise BridgeError("Bridge authentication failed.")
    return json.loads(data)


async def request(record, payload):
    # A concurrent first launch may still be opening its listener.
    for _ in range(60):
        raw = read(record)
        if raw:
            break
        await asyncio.sleep(0.05)
    else:
        raise BridgeError("Bridge is starting or stopping. Retry status.")
    info = json.loads(raw)
    key = bytes.fromhex(info["key"])
    try:
        async with asyncio.timeout(5):
            reader, writer = await asyncio.open_connection("127.0.0.1", info["port"])
    except OSError as exc:
        raise BridgeError("Cannot reach the local bridge. Retry status.") from exc
    try:
        async with asyncio.timeout(5):
            nonce = secrets.token_bytes(32)
            writer.write(nonce)
            await writer.drain()
            challenge = await reader.readexactly(32)
            proof = await reader.readexactly(32)
            if not hmac.compare_digest(proof, sign(key, b"server" + nonce + challenge)):
                raise BridgeError("Cannot verify the local bridge.")
            data = json.dumps(payload).encode() + b"\n"
            writer.write(sign(key, b"client" + challenge + data) + data)
            await writer.drain()
        async with asyncio.timeout(120):
            result = json.loads(await reader.readline())
        if "error" in result:
            raise BridgeError(result["error"])
        message = result["message"]
        if message is not None:
            return f"{message} (manager PID {info['pid']})"
        return None
    except (TimeoutError, ValueError, OSError, asyncio.IncompleteReadError) as exc:
        raise BridgeError(
            "Registration unconfirmed. Check bridge status before retrying."
        ) from exc
    finally:
        writer.close()


class Control:
    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.key = secrets.token_bytes(32)
        self.pending = set()
        self.drained = asyncio.Event()
        self.drained.set()
        self.closing = False

    async def handle(self, reader, writer):
        if self.closing:
            writer.close()
            return
        task = asyncio.current_task()
        self.pending.add(task)
        self.drained.clear()
        try:
            async with asyncio.timeout(5):
                payload = await receive(reader, writer, self.key)
            try:
                async with asyncio.timeout(110):
                    reply = {"message": await self.dispatch(payload)}
            except BridgeError as exc:
                reply = {"error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - never transmit raw library errors
                reply = {
                    "error": f"Bridge request failed ({type(exc).__name__}). Check status."
                }
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except (
            OSError,
            TimeoutError,
            BridgeError,
            ValueError,
            asyncio.IncompleteReadError,
        ):
            # Drop malformed or unauthenticated requests without disclosing state.
            return
        finally:
            writer.close()
            self.pending.discard(task)
            if not self.pending:
                self.drained.set()

    async def listen(self, record):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        info = {
            "port": self.server.sockets[0].getsockname()[1],
            "key": self.key.hex(),
            "pid": os.getpid(),
        }
        temp = record.with_suffix(f".{os.getpid()}.tmp")
        store(temp, json.dumps(info))
        temp.replace(record)

    async def close(self):
        self.closing = True
        self.server.close()
        for task in self.pending:
            task.cancel()
        await asyncio.gather(*self.pending, return_exceptions=True)
        await self.server.wait_closed()
