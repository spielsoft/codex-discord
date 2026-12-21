"""Launch context is a hint. Only a matching live thread may proceed."""

import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import psutil
from bridge.__main__ import main, parse
from bridge.codex import BridgeError
from bridge.discovery import discover, listener, private_socket


class Discovery(unittest.TestCase):
    def setUp(self):
        self.thread = str(uuid4())
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID=self.thread))

    def test_stdio_stops_check_and_run_before_credentials(self):
        parent = Mock(pid=123)
        parent.name.return_value = "codex"
        parent.cmdline.return_value = ["codex", "-c", "key=value", "app-server"]
        args = [
            "run",
            "--thread",
            self.thread,
            "--project",
            str(Path.cwd()),
            "--bot",
            "1",
            "--guild",
            "2",
            "--channel",
            "3",
            "--user",
            "4",
        ]
        with (
            patch("bridge.discovery.os.getppid", return_value=123),
            patch("bridge.discovery.psutil.Process", return_value=parent),
            patch("bridge.__main__.directory") as state,
            patch("bridge.__main__.connected") as connect,
            patch("bridge.__main__.prompt") as prompt,
        ):
            for command in (["check"], args):
                with self.assertRaisesRegex(BridgeError, "PID 123.*private standard"):
                    main(command)
            state.assert_not_called()
            connect.assert_not_called()
            prompt.assert_not_called()

    def test_windows_shell_between_worker_and_server(self):
        shell, server = Mock(), Mock(pid=444)
        shell.name.return_value = "pwsh.exe"
        shell.ppid.return_value = 444
        server.name.return_value = "Codex.exe"
        server.cmdline.return_value = [
            "codex.exe",
            "app-server",
            "--listen=ws://127.0.0.1:5003",
        ]
        with (
            patch("bridge.discovery.os.getppid", return_value=333),
            patch("bridge.discovery.psutil.Process", side_effect=[shell, server]),
        ):
            self.assertEqual(discover(self.thread), (444, 5003, None))

    def test_other_thread_never_inherits_launcher(self):
        with patch("bridge.discovery.ancestor") as ancestor:
            self.assertEqual(discover(str(uuid4())), (None, 46137, None))
            ancestor.assert_not_called()
        self.assertEqual(parse(["check"]).thread, self.thread)
        self.assertIsNone(listener(["codex", "exec", "app-server"]))

    def test_disallowed_endpoints_do_not_fall_back(self):
        for address in (
            "off",
            "ws://example.org:1234",
            "ws://127.0.0.1:80",
            "unix://relative",
        ):
            with (
                patch("bridge.discovery.ancestor", return_value=(111, address)),
                self.assertRaises(BridgeError),
            ):
                discover(self.thread)

    def test_access_denied_is_not_absence(self):
        with (
            patch("bridge.discovery.os.getppid", return_value=123),
            patch("bridge.discovery.psutil.Process", side_effect=psutil.AccessDenied()),
            self.assertRaisesRegex(BridgeError, "location unverified"),
        ):
            discover(self.thread)

    @unittest.skipUnless(os.name == "nt", "Windows CLI")
    def test_private_daemon_explains_shared_cli_without_trying_another_server(self):
        for address in (None, "unix://", "unix:///daemon.sock"):
            with (
                self.subTest(address=address),
                patch("bridge.discovery.ancestor", return_value=(211, address)),
                patch("bridge.__main__.connected") as connect,
                self.assertRaisesRegex(BridgeError, "serve.*local --project"),
            ):
                main(["check"])
            connect.assert_not_called()

    @unittest.skipIf(os.name == "nt", "Unix control socket only")
    def test_socket_resolved_to_one_private_endpoint(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            socket.socket(socket.AF_UNIX) as sock,
        ):
            root = Path(tmp)
            directory = root / "app-server-control"
            directory.mkdir(mode=0o700)
            path = root / "daemon"
            sock.bind(str(path))
            alias = directory / "app-server-control.sock"
            alias.symlink_to(path)
            with (
                patch.dict(os.environ, CODEX_HOME=tmp),
                patch("bridge.discovery.ancestor", return_value=(211, "unix://")),
            ):
                self.assertEqual(discover(self.thread), (211, None, path.resolve()))
                self.assertEqual(private_socket(alias), path.resolve())
                root.chmod(0o755)
                with self.assertRaises(BridgeError):
                    discover(self.thread)
