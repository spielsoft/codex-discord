"""Translate Desktop's newline framing to one Codex WebSocket. No RPC handling."""

import hashlib
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import psutil
from websockets.exceptions import ConnectionClosedError
from websockets.sync.client import connect, unix_connect

from .codex import BridgeError
from .storage import create, directory, read, store

LIMIT = 64 << 20


def forward(ws):
    eof = threading.Event()

    # A pipe reader works for Windows and macOS. Use an independent raw fd:
    # a blocked daemon reader must not own Python's buffered stdin at exit.
    def upload():
        try:
            with os.fdopen(os.dup(0), "rb") as source:
                while line := source.readline(LIMIT + 1):
                    if len(line) > LIMIT or not line.endswith(b"\n"):
                        raise BridgeError("Invalid Desktop framing.")
                    if line.strip():
                        ws.send(line.rstrip(b"\r\n").decode("utf-8"))
                eof.set()
        except Exception:  # noqa: BLE001 - do not report GUI payloads in thread errors
            ws.close(code=1011)
        finally:
            ws.close()

    threading.Thread(target=upload, daemon=True).start()
    try:
        for frame in ws:
            if not isinstance(frame, str) or "\n" in frame or "\r" in frame:
                raise BridgeError("Invalid Codex response framing.")
            sys.stdout.buffer.write(frame.encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()
    except ConnectionClosedError:
        # Some Codex builds close the socket without a WebSocket acknowledgement.
        if not eof.is_set():
            raise


@contextmanager
def child_process(command, *, key=None, background=False):
    startup = handle = None
    if key is not None:
        import msvcrt

        import win32api

        # The server inherits a zero-access reference to the temporary file.
        # Neither exit order nor a forced shutdown can orphan its capability.
        me = win32api.GetCurrentProcess()
        handle = win32api.DuplicateHandle(
            me, msvcrt.get_osfhandle(key.fileno()), me, 0, True, 0
        )
        startup = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [int(handle)]})
    try:
        child = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL if background else None,
            creationflags=subprocess.CREATE_NO_WINDOW if background else 0,
            startupinfo=startup,
        )
    finally:
        if handle is not None:
            handle.Close()
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def windows_job():
    # A force-closed adapter must not leave a server listening on Windows.
    import win32api
    import win32job

    # pywin32 requires a string. Never share a kill-on-close job across launches.
    job = win32job.CreateJobObject(None, "codex-discord-" + secrets.token_hex(16))
    kind = win32job.JobObjectExtendedLimitInformation
    info = win32job.QueryInformationJobObject(job, kind)
    info["BasicLimitInformation"]["LimitFlags"] |= (
        win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    win32job.SetInformationJobObject(job, kind, info)
    win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
    # The OS closes this handle on process exit; do not close it from within the job.
    job.Detach()


def wait_for_listener(child, port):
    # Never send a capability to a process that won a port allocation race.
    deadline = time.monotonic() + 20
    try:
        parent = psutil.Process(child.pid)
        while child.poll() is None and time.monotonic() < deadline:
            for proc in (parent, *parent.children(recursive=True)):
                try:
                    sockets = proc.net_connections(kind="tcp4")
                except psutil.NoSuchProcess:
                    continue
                if (
                    any(
                        conn.status == psutil.CONN_LISTEN
                        and conn.laddr == ("127.0.0.1", port)
                        for conn in sockets
                    )
                    and child.poll() is None
                ):
                    return
            time.sleep(0.05)
    except psutil.Error as exc:
        raise BridgeError("Could not verify ownership of the Codex listener.") from exc
    raise BridgeError("Codex did not confirm its loopback listener.")


@contextmanager
def loopback_server(command, state, port, *, background=False):
    token = secrets.token_urlsafe(32)
    endpoint = f"ws://127.0.0.1:{port}"
    path = state / f"server-{port}.key"
    flags = [
        "--listen",
        endpoint,
        "--ws-auth",
        "capability-token",
        "--ws-token-sha256",
        hashlib.sha256(token.encode()).hexdigest(),
    ]
    with ExitStack() as stack:
        key = (
            stack.enter_context(create(path, temporary=True))
            if os.name == "nt"
            else None
        )
        child = stack.enter_context(
            child_process([*command, *flags], key=key, background=background)
        )
        wait_for_listener(child, port)
        if key is None:
            store(path, token)
        else:
            key.write(token.encode())
            key.flush()
        try:
            yield child, endpoint, token
        finally:
            if key is None and read(path) == token:
                path.unlink()


@contextmanager
def loopback(command):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    with (
        loopback_server(command, directory(), port) as (_, endpoint, token),
        connect(
            endpoint,
            additional_headers={"Authorization": "Bearer " + token},
            proxy=None,
            max_size=LIMIT,
            close_timeout=2,
        ) as ws,
    ):
        yield ws


@contextmanager
def private_unix(command):
    # Short private path: macOS Unix addresses are limited to 104 bytes.
    with tempfile.TemporaryDirectory(prefix="s-", dir=directory()) as tmp:
        path = Path(tmp).resolve() / "rpc"
        if len(os.fsencode(path)) >= 104:
            raise BridgeError(
                "Private socket path too long. Use a shared CLI server instead."
            )
        with child_process([*command, "--listen", f"unix://{path}"]) as child:
            deadline = time.monotonic() + 20
            while not path.is_socket():
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise BridgeError("Codex did not open its private socket.")
                time.sleep(0.025)
            with unix_connect(str(path), max_size=LIMIT, close_timeout=2) as ws:
                yield ws


def serve(command):
    def stop(*_):
        raise SystemExit(0)

    if os.name == "nt":
        windows_job()
    else:
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGHUP, stop)
    with (loopback if os.name == "nt" else private_unix)(command) as ws:
        forward(ws)
