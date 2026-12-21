"""Per-user storage outside the checkout; no Keychain or credential UI."""

import getpass
import os
import sqlite3
import stat
import sys
import time
import warnings
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

from . import REPO_ROOT
from .codex import BridgeError


@contextmanager
def reserve(directory, bot, channel, thread, *, share_bot=False):
    """OS-backed SQLite locks release even if a bridge crashes. Never unlink them."""
    with ExitStack() as stack:
        for kind, key in (("bot", bot), ("channel", channel), ("thread", thread)):
            if key is None:
                continue  # A probe uses Discord but has no Codex thread.
            path = directory / f"{kind}-{key}.lock"
            db = stack.enter_context(closing(sqlite3.connect(path, timeout=0)))
            try:
                if kind == "bot" and share_bot:
                    # BEGIN alone is deferred. A read holds a shared lock until
                    # close; it cannot coexist with a dedicated bot's EXCLUSIVE.
                    db.execute("BEGIN")
                    db.execute("SELECT count(*) FROM sqlite_schema").fetchone()
                else:
                    db.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                if kind == "bot":
                    raise BridgeError(
                        "Bot in use. Choose another bot or start all routes "
                        "with --share-bot. Existing routes were not changed."
                    ) from exc
                raise BridgeError(
                    f"Cannot reserve {kind}. Check for another running bridge."
                ) from exc
        yield


def identify_delay(directory, bot):
    """Claim one Gateway Identify slot across local processes, or return seconds to retry."""
    with closing(sqlite3.connect(directory / "gateway.sqlite3")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS login (bot TEXT PRIMARY KEY, at REAL)")
        row = db.execute("SELECT at FROM login WHERE bot = ?", (str(bot),)).fetchone()
        now = time.time()
        # Discord limits Identify per five seconds. Leave some network margin.
        if row and 0 <= now - row[0] < 5.5:
            return 5.5 - (now - row[0])
        db.execute("INSERT OR REPLACE INTO login VALUES (?, ?)", (str(bot), now))
        return 0


def directory(*, create=True):
    path = Path.home() / ".codex-discord-bridge"
    if path.resolve().is_relative_to(REPO_ROOT):
        raise BridgeError("Refusing to store bridge state in the repository.")
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    elif not path.exists():
        return path
    check(path, directory=True)
    return path


def check(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not expected(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise BridgeError("Unexpected link or file type in bridge storage.")
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise BridgeError("Bridge storage must be private to your user.")


def create(path, *, temporary=False):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    if temporary:
        flags |= os.O_TEMPORARY
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise BridgeError(
            "Entry already exists. Choose another port or remove the stale entry first."
        ) from None
    return os.fdopen(fd, "wb")


def store(path, value):
    with create(path) as out:
        out.write(value.encode())


def _windows_server_reader(path, flags):
    # The ordinary CRT reader omits FILE_SHARE_DELETE, which Windows requires
    # while the Desktop adapter holds a delete-on-close handle.
    import msvcrt

    import win32file as fs

    handle = fs.CreateFile(
        path,
        fs.GENERIC_READ,
        fs.FILE_SHARE_READ | fs.FILE_SHARE_WRITE | fs.FILE_SHARE_DELETE,
        None,
        fs.OPEN_EXISTING,
        fs.FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    fd = msvcrt.open_osfhandle(int(handle), flags)
    handle.Detach()
    return fd


def read(path):
    try:
        check(path)
    except FileNotFoundError:
        return None
    try:
        if os.name == "nt" and path.match("server-*.key"):
            with open(path, encoding="utf-8-sig", opener=_windows_server_reader) as src:
                return src.read().strip()
        return path.read_text(encoding="utf-8-sig").strip()
    except UnicodeDecodeError:
        raise BridgeError("Save the token file as UTF-8 text.") from None


def prompt():
    if not sys.stdin.isatty():
        raise BridgeError(
            "No stored bot token. Run probe --remember in an interactive console first."
        )
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = getpass.getpass("Discord bot token (hidden): ").strip()
    if not token:
        raise BridgeError("No token provided.")
    return token
