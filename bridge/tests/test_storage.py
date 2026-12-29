import contextlib
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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

    def test_utf8_token_file_accepts_bom(self):
        path = self.state / "bot.key"
        store(path, "\ufefffixture\r\n")
        self.assertEqual(read(path), "fixture")

    def test_utf16_token_file_reports_required_encoding(self):
        path = self.state / "bot.key"
        store(path, "")
        path.write_bytes("fixture\r\n".encode("utf-16"))
        with self.assertRaisesRegex(BridgeError, "UTF-8") as error:
            read(path)
        self.assertNotIn("fixture", str(error.exception))

    def test_missing_project_or_file_reports_directory_error(self):
        file = self.state / "file"
        file.touch()
        for path in (self.state / "missing", file):
            with (
                contextlib.redirect_stderr(io.StringIO()) as errors,
                self.assertRaises(SystemExit) as exit_code,
            ):
                parse(["local", "--project", str(path)])
            self.assertEqual(exit_code.exception.code, 2)
            self.assertIn("Choose an existing project directory.", errors.getvalue())

    def test_check_does_not_create_state_or_prompt_for_discord(self):
        with (
            patch("bridge.__main__.directory", return_value=self.state) as directory,
            patch("bridge.__main__.prompt") as prompt,
            patch("bridge.__main__.invoke") as service,
            self.assertRaisesRegex(BridgeError, "No bridge server key"),
        ):
            main(["check", "--thread", str(uuid4()), "--port", "46137"])
        directory.assert_called_once_with(create=False)
        prompt.assert_not_called()
        service.assert_not_called()
        self.assertEqual(list(self.state.iterdir()), [])

    def test_unreachable_endpoint_does_not_claim_thread_is_absent(self):
        store(self.state / "server-46137.key", "fixture")
        with (
            patch("bridge.__main__.directory", return_value=self.state),
            patch("bridge.__main__.connected", side_effect=ConnectionRefusedError),
            self.assertRaisesRegex(BridgeError, "unverified"),
        ):
            main(["check", "--thread", str(uuid4()), "--port", "46137"])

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
            patch("bridge.__main__.invoke", return_value="verified") as service,
            patch("bridge.__main__.check_thread", return_value="local"),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(main([*args, "--remember"]), 0)
            self.assertEqual(read(credential), "dummy")
            self.assertEqual(main([*args, "--remember"]), 0)
            self.assertEqual(
                main(["run", *args[1:], "--user", "3", "--thread", str(uuid4())]), 0
            )
            self.assertIsNone(service.await_args.args[2]["token"])
            self.assertEqual(service.await_args.kwargs["bearer"], "local")
            self.assertNotIn("bearer", service.await_args.args[2])
            prompt.assert_called_once()
            self.assertNotIn("dummy", output.getvalue())

    def test_failed_or_temporary_probe_does_not_save(self):
        with (
            patch("bridge.__main__.directory", return_value=self.state),
            patch("bridge.__main__.prompt", return_value="dummy"),
            patch("bridge.__main__.invoke", return_value="verified") as service,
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
            patch("bridge.__main__.invoke", return_value="verified") as service,
            patch("bridge.__main__.check_thread", return_value="local"),
            reserve(self.state, 11, 1, str(uuid4()), share_bot=True),
        ):
            self.assertEqual(main([*args, "--remember"]), 0)
            self.assertEqual(
                main(["run", *args[1:], "--user", "3", "--thread", str(uuid4())]), 0
            )

            self.assertEqual(service.await_count, 2)
            self.assertTrue(
                all(call.args[2]["token"] is None for call in service.await_args_list)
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
        # Different Codex endpoints can have separate manager processes.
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
        def start(args, **kwargs):
            token = read(self.state / "server-46137.key")
            self.assertTrue(token)
            self.assertNotIn(token, args)
            if "--remote" in args:
                self.assertEqual(kwargs["env"][LOCAL_ENV], token)
            else:
                self.assertIn("--ws-token-sha256", args)
            self.assertIn("ws://127.0.0.1:46137", args)
            raise KeyboardInterrupt

        commands = [["serve"]]
        if os.name == "nt":
            commands.append(["local", "--start-server", "--project", str(self.state)])
        for argv in commands:
            with (
                self.subTest(command=argv[0]),
                patch("bridge.__main__.subprocess.call", side_effect=start) as run,
                patch("bridge.relay.child_process") as launch,
                patch("bridge.relay.windows_job"),
                patch("bridge.relay.wait_for_listener"),
            ):
                child = launch.return_value.__enter__.return_value
                child.wait.side_effect = lambda: start(launch.call_args.args[0])
                with self.assertRaises(KeyboardInterrupt):
                    local_command(parse(argv), self.state)
                if argv[0] == "local":
                    self.assertIn("--remote", run.call_args.args[0])
                    launch.return_value.__exit__.assert_called_once()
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

    @unittest.skipIf(os.name == "nt", "Unix socket metadata")
    def test_only_protected_macos_socket_is_excluded_from_tmp_grant(self):
        tmp = Path("/tmp").resolve()
        uid = os.geteuid()
        folder = tmp / f"codex-daemon-{uid}"
        path = folder / ("a" * 64)
        policy = {"type": "workspaceWrite", "writableRoots": [str(tmp)]}
        settings = {
            "cwd": str(self.state),
            "approvalPolicy": "on-request",
            "sandbox": policy,
        }
        parent = SimpleNamespace(st_uid=uid, st_mode=stat.S_IFDIR | 0o700)
        node = SimpleNamespace(st_uid=uid, st_mode=stat.S_IFSOCK | 0o600)
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(
                Path,
                "lstat",
                autospec=True,
                side_effect=lambda p: parent if p == folder else node,
            ),
        ):
            verify_settings(settings, self.state, path)
            for other in (
                tmp / "ordinary" / path.name,
                tmp / f"codex-daemon-{uid + 1}" / path.name,
                folder / "not-a-daemon",
                folder / "child" / path.name,
            ):
                with self.subTest(other=other), self.assertRaises(BridgeError):
                    verify_settings(settings, self.state, other)
            for target, attr, value in (
                (sys, "platform", "linux"),
                (parent, "st_uid", uid + 1),
                (node, "st_uid", uid + 1),
                (parent, "st_mode", stat.S_IFDIR | 0o755),
                (node, "st_mode", stat.S_IFSOCK | 0o660),
                (node, "st_mode", stat.S_IFREG | 0o600),
                (parent, "st_mode", stat.S_IFLNK | 0o700),
            ):
                with (
                    self.subTest(attr=attr, value=value),
                    patch.object(target, attr, value),
                    self.assertRaises(BridgeError),
                ):
                    verify_settings(settings, self.state, path)
            for extra in (
                folder,
                Path.home() / ".codex-discord-bridge",
                Path.home() / ".codex-discord",
            ):
                with (
                    patch.dict(policy, writableRoots=[str(tmp), str(extra)]),
                    self.assertRaises(BridgeError),
                ):
                    verify_settings(settings, self.state, path)

    def test_session_scope(self):
        allowed = {
            "approvalPolicy": "on-request",
            "sandboxPolicy": {"type": "workspaceWrite"},
            "cwd": str(self.state),
        }
        verify_settings(allowed, self.state)
        for policy in (
            {"type": "readOnly", "networkAccess": True},
            {"type": "workspaceWrite", "networkAccess": True},
            {"type": "workspaceWrite", "writableRoots": [str(Path.home())]},
            {
                "type": "workspaceWrite",
                "writableRoots": [str(Path.home() / ".codex-discord")],
            },
            {
                "type": "workspaceWrite",
                "writableRoots": [str(Path.home() / ".codex-discord-bridge")],
            },
        ):
            with self.subTest(policy=policy), self.assertRaises(BridgeError):
                verify_settings({**allowed, "sandboxPolicy": policy}, self.state)
        with self.assertRaises(BridgeError):
            verify_settings(allowed, self.state, self.state / "socket")
        for change in [
            {"approvalPolicy": "never"},
            {"sandboxPolicy": {"type": "dangerFullAccess"}},
            {"cwd": str(self.state.parent)},
        ]:
            with self.assertRaises(BridgeError):
                verify_settings({**allowed, **change}, self.state)
