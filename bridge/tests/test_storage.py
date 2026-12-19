import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from bridge.__main__ import LOCAL_ENV, local_command, main, parse
from bridge.codex import BridgeError, verify_settings
from bridge.storage import identify_delay, read, reserve, store


class Storage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)

    def test_private_and_exclusive(self):
        path = self.state / "bot.key"
        self.assertIsNone(read(path))
        store(path, "test-credential")
        with self.assertRaises(BridgeError):
            store(path, "other")
        self.assertEqual(read(path), "test-credential")
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.chmod(0o644)
            with self.assertRaises(BridgeError):
                read(path)

    def probe_args(self):
        return [
            "probe",
            "--bot",
            "11",
            "--project",
            str(Path.cwd()),
            "--guild",
            "1",
            "--channel",
            "2",
        ]

    def test_remember_once_after_verified_probe(self):
        credential = self.state / "bot-11.key"
        args = self.probe_args()
        with (
            patch("bridge.__main__.directory", return_value=self.state),
            patch("bridge.__main__.prompt", return_value="dummy") as prompt,
            patch("bridge.__main__.service") as service,
            patch("bridge.__main__.Gateway"),
            patch("bridge.__main__.local_command", return_value="local"),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(main([*args, "--remember"]), 0)
            self.assertEqual(read(credential), "dummy")
            self.assertEqual(main([*args, "--remember"]), 0)
            self.assertEqual(
                main(["run", *args[1:], "--user", "3", "--thread", str(uuid4())]), 0
            )
            self.assertEqual(service.await_args.args[1], "dummy")
            prompt.assert_called_once()
            self.assertNotIn("dummy", output.getvalue())

    def test_failed_or_temporary_probe_does_not_save(self):
        with (
            patch("bridge.__main__.directory", return_value=self.state),
            patch("bridge.__main__.prompt", return_value="dummy"),
            patch("bridge.__main__.service") as service,
            patch("bridge.__main__.Gateway"),
        ):
            main(self.probe_args())
            service.side_effect = BridgeError("Rejected")
            with self.assertRaises(BridgeError):
                main([*self.probe_args(), "--remember"])
            self.assertFalse((self.state / "bot-11.key").exists())

    def test_reject_custom_file_in_project_or_checkout(self):
        for path in [self.state, Path.cwd()]:
            with (
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                parse(
                    [
                        *self.probe_args(),
                        "--project",
                        str(self.state),
                        "--token-file",
                        str(path / "unsafe.key"),
                    ]
                )

    def test_exclusive_route_and_release(self):
        with reserve(self.state, 1, 2, "a"):
            for route in [(1, 3, "b"), (4, 2, "b"), (4, 3, "a")]:
                with self.assertRaises(BridgeError), reserve(self.state, *route):
                    self.fail("conflicting route acquired")
            with reserve(self.state, 4, 3, "b"):
                pass
        with reserve(self.state, 1, 2, "a"):
            pass

    def test_shared_bot_still_requires_unique_channel_and_thread(self):
        with reserve(self.state, 1, 2, "a", share_bot=True):
            with reserve(self.state, 1, 3, "b", share_bot=True):
                for route in [(1, 2, "c"), (4, 3, "c"), (1, 4, "a"), (4, 4, "b")]:
                    with (
                        self.assertRaises(BridgeError),
                        reserve(self.state, *route, share_bot=True),
                    ):
                        self.fail("accepted conflicting channel or thread")
            with reserve(self.state, 1, 3, None, share_bot=True):
                pass
            with (
                self.assertRaisesRegex(BridgeError, "Bot in use"),
                reserve(self.state, 1, 3, "b"),
            ):
                self.fail("dedicated route entered while shared route still active")
        with (
            reserve(self.state, 1, 2, "a"),
            self.assertRaisesRegex(BridgeError, "Bot in use"),
            reserve(self.state, 1, 3, "b", share_bot=True),
        ):
            self.fail("shared route bypassed dedicated bot")

    def test_probe_and_run_reuse_token_without_displacing_first_route(self):
        store(self.state / "bot-11.key", "dummy")
        args = [*self.probe_args(), "--share-bot"]
        with (
            patch("bridge.__main__.directory", return_value=self.state),
            patch("bridge.__main__.prompt") as prompt,
            patch("bridge.__main__.service") as service,
            patch("bridge.__main__.Gateway"),
            patch("bridge.__main__.local_command", return_value="local"),
            reserve(self.state, 11, 1, str(uuid4()), share_bot=True),
        ):
            self.assertEqual(main([*args, "--remember"]), 0)
            self.assertEqual(
                main(["run", *args[1:], "--user", "3", "--thread", str(uuid4())]), 0
            )
            with self.assertRaises(BridgeError):
                main(self.probe_args())
            self.assertEqual(service.await_count, 2)
            self.assertTrue(
                all(call.args[1] == "dummy" for call in service.await_args_list)
            )
            prompt.assert_not_called()

    def test_login_spacing_is_per_bot(self):
        with patch("bridge.storage.time.time", side_effect=[100, 101, 103, 105.5, 106]):
            self.assertEqual(identify_delay(self.state, 1), 0)
            self.assertEqual(identify_delay(self.state, 2), 0)
            self.assertEqual(identify_delay(self.state, 1), 2.5)
            self.assertEqual(identify_delay(self.state, 1), 0)
            self.assertEqual(identify_delay(self.state, 1), 5)

    def test_shared_route_from_separate_process(self):
        # The real bridge instances are independent processes, not tasks.
        script = """
import sys
from pathlib import Path
from bridge.codex import BridgeError
from bridge.storage import reserve
root = Path(sys.argv[1])
with reserve(root, 1, 3, "b", share_bot=True):
    for route in [(4, 2, "c"), (4, 5, "a"), (1, 5, "c")]:
        try:
            with reserve(root, *route):
                raise AssertionError("conflict not blocked")
        except BridgeError:
            pass
"""
        with reserve(self.state, 1, 2, "a", share_bot=True):
            subprocess.run(
                [sys.executable, "-B", "-c", script, str(self.state)],
                check=True,
                timeout=10,
            )
            with reserve(self.state, 1, 3, "b", share_bot=True):
                pass

    @patch("bridge.__main__.shutil.which", return_value="codex")
    def test_server_secret_lifetime(self, which):
        def start(args):
            token = read(self.state / "server-46137.key")
            self.assertTrue(token)
            self.assertNotIn(token, args)
            self.assertIn("--ws-token-sha256", args)
            self.assertIn("ws://127.0.0.1:46137", args)
            raise KeyboardInterrupt

        with (
            patch("bridge.__main__.subprocess.call", side_effect=start),
            self.assertRaises(KeyboardInterrupt),
        ):
            local_command(parse(["serve"]), self.state)
        self.assertFalse(list(self.state.iterdir()))

    @patch("bridge.__main__.shutil.which", return_value="codex")
    def test_cli_resume_no_shell_or_secret_in_argv(self, which):
        session = str(uuid4())
        store(self.state / "server-46137.key", "dummy-bearer")
        with patch("bridge.__main__.subprocess.call", return_value=0) as proc:
            local_command(
                parse(["local", "--thread", session, "--project", str(self.state)]),
                self.state,
            )
            self.assertEqual(proc.call_args.args[0][-2:], ["resume", session])
            self.assertNotIn("dummy-bearer", proc.call_args.args[0])
            self.assertEqual(proc.call_args.kwargs["env"][LOCAL_ENV], "dummy-bearer")
            self.assertEqual(proc.call_args.kwargs["cwd"], self.state.resolve())

    def test_session_scope(self):
        allowed = {
            "approvalPolicy": "on-request",
            "sandboxPolicy": {"type": "workspaceWrite"},
            "cwd": str(self.state),
        }
        verify_settings(allowed, self.state)
        for change in [
            {"approvalPolicy": "never"},
            {"sandboxPolicy": {"type": "dangerFullAccess"}},
            {"cwd": str(self.state.parent)},
        ]:
            with self.assertRaises(BridgeError):
                verify_settings({**allowed, **change}, self.state)
