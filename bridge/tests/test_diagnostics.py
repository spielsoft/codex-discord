"""Token-entry and Discord diagnostics using only stand-ins."""

import asyncio
import getpass
import io
import os
import sqlite3
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import discord
from bridge.codex import BridgeError
from bridge.hub import Hub
from bridge.storage import directory, prompt, read_bot_token, reserve, save_bot_token


class TokenEntry(unittest.TestCase):
    def setUp(self):
        self.console = SimpleNamespace(isatty=lambda: True)
        self.enterContext(patch.object(sys, "stdin", self.console))

    def test_unavailable_console_never_reads_input(self):
        closed = io.StringIO()
        closed.close()
        with patch.object(getpass, "getpass") as get:
            for stream in (None, closed, io.StringIO("private")):
                with (
                    patch.object(sys, "stdin", stream),
                    self.assertRaisesRegex(BridgeError, "--token-file"),
                ):
                    prompt()
            get.assert_not_called()

    def test_hidden_prompt_no_echo_fallback_or_exception_details(self):
        def unsafe(_prompt):
            warnings.warn("fixture", getpass.GetPassWarning)
            self.fail("fell back to visible input")

        for failure, hint in (
            (unsafe, "hidden input"),
            (EOFError("fixture"), "ended"),
            (OSError("fixture"), "hidden input"),
        ):
            with (
                patch.object(getpass, "getpass", side_effect=failure),
                self.assertRaisesRegex(BridgeError, hint) as raised,
            ):
                prompt()
            self.assertNotIn("fixture", str(raised.exception))

    def test_invalid_pastes_are_redacted(self):
        for value in (
            "Bot fixture",
            '"fixture"',
            "fixture\nsecond",
            "fixture\0",
            "fixture\u200b",
        ):
            with (
                patch.object(getpass, "getpass", return_value=value),
                self.assertRaisesRegex(BridgeError, "raw Discord bot token") as error,
            ):
                prompt()
            self.assertNotIn("fixture", str(error.exception))
        with (
            patch.object(getpass, "getpass", return_value=" "),
            self.assertRaisesRegex(BridgeError, "No bot token"),
        ):
            prompt()

    @unittest.skipUnless(os.name == "nt", "Windows hidden console")
    def test_windows_hidden_paste_and_control_v(self):
        import msvcrt

        with (
            patch.object(sys, "__stdin__", self.console),
            patch.object(msvcrt, "putwch") as output,
            patch.object(msvcrt, "getwch", side_effect="fixture\r\x16\r"),
        ):
            self.assertEqual(prompt(), "fixture")
            with self.assertRaisesRegex(BridgeError, r"Ctrl\+V"):
                prompt()
        self.assertNotIn("fixture", "".join(c.args[0] for c in output.call_args_list))

    def test_storage_errors_distinguish_save_failure_from_failed_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path = home / "bot-1.key"
            save_bot_token(path, "first")
            with self.assertRaisesRegex(BridgeError, "unchanged"):
                save_bot_token(path, "second")
            self.assertEqual(read_bot_token(path), "first")
            for target, work, hint in (
                ("bridge.storage.read", lambda: read_bot_token(path), "Cannot read"),
                (
                    "bridge.storage.store",
                    lambda: save_bot_token(path, "fixture"),
                    "Probe succeeded",
                ),
                ("pathlib.Path.mkdir", directory, "Cannot access"),
            ):
                with (
                    patch.object(Path, "home", return_value=home),
                    patch(target, side_effect=PermissionError("fixture")),
                    self.assertRaisesRegex(BridgeError, hint) as error,
                ):
                    work()
                self.assertNotIn("fixture", str(error.exception))

    def test_inaccessible_storage_does_not_claim_bot_in_use(self):
        with (
            patch(
                "bridge.storage.sqlite3.connect",
                side_effect=sqlite3.OperationalError("fixture"),
            ),
            self.assertRaisesRegex(BridgeError, "write access") as error,
            reserve(Path("."), 1, 2, None),
        ):
            self.fail("reserved an inaccessible database")
        self.assertNotIn("fixture", str(error.exception))


class DiscordErrors(unittest.IsolatedAsyncioTestCase):
    async def test_probe_diagnostics(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hub = Hub(Path(tmp.name), "test", None)
        args = SimpleNamespace(
            bot=11, guild=1, channel=2, share_bot=False, command="probe"
        )

        async def ready(bot, token, **kwargs):
            bot.ready.set()
            await asyncio.Future()

        response = SimpleNamespace(status=403, reason="fixture")
        for start, send, hint in (
            (discord.LoginFailure("fixture"), None, "rejected"),
            (discord.Forbidden(response, "fixture"), None, "denied login"),
            (sqlite3.OperationalError("fixture"), None, "login database"),
            (ConnectionError("fixture"), None, "network"),
            (ready, discord.Forbidden(response, "fixture"), "Send Messages"),
            (ready, TimeoutError("fixture"), "delivery unconfirmed"),
        ):
            with (
                patch("bridge.hub.Gateway.start", autospec=True, side_effect=start),
                patch("bridge.hub.Binding.verify"),
                patch("bridge.hub.probe", side_effect=send),
                self.assertRaisesRegex(BridgeError, hint) as raised,
            ):
                await asyncio.wait_for(hub.probe(args, "fixture"), 2)
            self.assertNotIn("fixture", str(raised.exception))
            self.assertFalse(hub.links)

        with (
            patch("bridge.hub.Gateway.start") as start,
            self.assertRaisesRegex(BridgeError, "raw Discord bot token"),
        ):
            await hub.probe(args, "Bot fixture")
        start.assert_not_called()
