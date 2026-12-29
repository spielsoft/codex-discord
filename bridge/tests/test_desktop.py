"""Launch selection only. Never start a real desktop or modify its environment."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import psutil
from bridge.codex import BridgeError
from bridge.desktop import (
    NATIVE,
    desktop_args,
    helper_runtime,
    launch,
    running_pid,
    runtime,
    settings,
)


class Desktop(unittest.TestCase):
    @staticmethod
    def mac_process(pid, uid):
        process = Mock(pid=pid, info={"name": "ChatGPT"})
        process.uids.return_value.real = uid
        return process

    def test_selects_only_gui_stdio(self):
        argv = [
            "codex",
            "-c",
            "key=value",
            "app-server",
            "--analytics-default-enabled",
            "-c",
            "config=one two",
            "--mcp-launch-cwd",
            "name",
            "path with spaces",
        ]
        for suffix in (
            [],
            ["--stdio"],
            ["--listen", "stdio://"],
            ["--listen=stdio://"],
        ):
            self.assertEqual(desktop_args(argv + suffix), argv[1:])
        for other in (
            ["--help"],
            ["exec", "app-server"],
            ["app-server", "daemon", "version"],
            ["app-server", "proxy"],
            ["app-server", "--analytics-default-enabled", "proxy"],
            ["app-server", "-c", "key=value", "daemon", "version"],
            ["app-server", "--strict-config", "generate-json-schema", "--out", "out"],
            ["app-server", "--listen", "unix://"],
            ["app-server", "--print-startup-config"],
        ):
            self.assertIsNone(desktop_args(["codex", *other]))
        options = ["app-server", "--log-dir", "proxy", "--enable", "daemon"]
        self.assertEqual(desktop_args(["codex", *options]), options)

    def test_does_not_replace_overrides(self):
        for name in ("CODEX_CLI_PATH", "CODEX_APP_SERVER_WS_URL", NATIVE):
            with (
                patch.dict(os.environ, {name: "existing"}),
                self.assertRaises(BridgeError),
            ):
                settings(None, None, None)
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "platform", "darwin"),
            patch(
                "bridge.desktop.subprocess.run", return_value=Mock(stdout=b"configured")
            ),
            self.assertRaises(BridgeError),
        ):
            settings(None, None, None)

    def test_child_forwards_without_starting_a_second_relay(self):
        native = str(
            Path(sys.executable).with_name("codex.exe" if os.name == "nt" else "codex")
        )
        with (
            patch.dict(os.environ, {"CODEX_APP_RUNTIME_CLI_PATH": native}, clear=True),
            patch.object(sys, "argv", ["adapter", "app-server", "--stdio"]),
            patch("bridge.desktop.executable", side_effect=lambda p: p),
            patch(
                "bridge.desktop.subprocess.call"
                if os.name == "nt"
                else "bridge.desktop.os.execv",
                side_effect=SystemExit(0),
            ) as dispatch,
            self.assertRaises(SystemExit) as result,
        ):
            runtime()
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(dispatch.call_args.args[-1], [native, "app-server", "--stdio"])

    def test_filtered_helper_uses_native_ancestor_not_project_path(self):
        with (
            patch.dict(
                os.environ,
                {"CODEX_APP_RUNTIME_CLI_PATH": "codex-discord-runtime"},
                clear=True,
            ),
            patch("bridge.desktop.os.getppid", return_value=100),
            patch("bridge.desktop.psutil.Process") as process,
        ):
            process.return_value.name.return_value = "codex.exe"
            process.return_value.exe.return_value = sys.executable
            self.assertEqual(helper_runtime(), Path(sys.executable).resolve())

    def test_refuses_running_app(self):
        with (
            patch.object(sys, "argv", ["codex-discord-desktop"]),
            patch.object(sys, "platform", "darwin"),
            patch("bridge.desktop.os.getuid", return_value=502, create=True),
            patch("bridge.desktop.settings", return_value=(Path("ChatGPT.app"), {})),
            patch(
                "bridge.desktop.psutil.process_iter",
                return_value=[self.mac_process(101, 501), self.mac_process(202, 502)],
            ),
            patch("bridge.desktop.subprocess.run") as run,
            self.assertRaisesRegex(SystemExit, "already running.*PID 202"),
        ):
            launch()
        run.assert_not_called()

    def test_mac_launch_scoped_to_single_application(self):
        env = {"CODEX_CLI_PATH": "/test path/runtime", NATIVE: "/test path/codex"}
        app = Path("Example folder/ChatGPT.app")
        with (
            patch.object(sys, "argv", ["codex-discord-desktop"]),
            patch.object(sys, "platform", "darwin"),
            patch("bridge.desktop.os.getuid", return_value=502, create=True),
            patch("bridge.desktop.settings", return_value=(app, env)),
            patch(
                "bridge.desktop.psutil.process_iter",
                return_value=[self.mac_process(101, 501)],
            ),
            patch("bridge.desktop.subprocess.run") as run,
        ):
            self.assertEqual(launch(), 0)
            run.assert_called_once_with(
                [
                    "/usr/bin/open",
                    "-a",
                    str(app),
                    "--env",
                    "CODEX_CLI_PATH=/test path/runtime",
                    "--env",
                    NATIVE + "=/test path/codex",
                ],
                check=True,
            )

    def test_windows_launch_scoped_to_child(self):
        env = {"CODEX_CLI_PATH": "example runtime.exe", NATIVE: "example codex.exe"}
        app = Path("Example folder/ChatGPT.exe")
        other = Mock(pid=101, info={"name": "ChatGPT.exe"})
        other.username.return_value = "OTHERDOMAIN\\current"
        with (
            patch.object(sys, "argv", ["desktop"]),
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop.settings", return_value=(app, env)),
            patch("bridge.desktop.psutil.Process") as current,
            patch("bridge.desktop.psutil.process_iter", return_value=[other]),
            patch("bridge.desktop.subprocess.Popen") as popen,
        ):
            current.return_value.username.return_value = "LAB\\current"
            before = os.environ.copy()
            self.assertEqual(launch(), 0)
            popen.assert_called_once_with([str(app)], env={**before, **env})
            self.assertEqual(os.environ.copy(), before)

    def test_store_shortcut_follows_updates_but_explicit_paths_stay_pinned(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        adapter = base / "codex-discord-runtime.exe"
        adapter.touch()
        adapter.chmod(0o755)
        with (
            patch.dict(os.environ, {"SystemRoot": str(base)}, clear=True),
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop.subprocess.run") as query,
        ):
            for version, name in (("1", "ChatGPT.exe"), ("2", "Codex.exe")):
                root = base / ("OpenAI.Codex_" + version)
                app = root / "app" / name
                cli = root / "app/resources/codex.exe"
                cli.parent.mkdir(parents=True)
                for path in (app, cli):
                    path.touch()
                    path.chmod(0o755)
                query.return_value.stdout = str(root) + "\r\n"
                gui, env = settings(None, None, adapter)
                self.assertEqual(gui, app)
                self.assertEqual(env[NATIVE], str(cli))
                if version == "1":
                    old = app, cli
                    app.unlink()
                    cli.unlink()
            with self.assertRaises(BridgeError):
                settings(*old, adapter)
            self.assertEqual(query.call_count, 2)

    def test_windows_gui_cannot_be_its_own_runtime(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop.executable", side_effect=lambda p: p.resolve()),
            self.assertRaisesRegex(BridgeError, "Codex executable"),
        ):
            settings(Path("Codex.exe"), Path("app/../Codex.exe"), Path("adapter.exe"))

    def test_windows_finds_current_user_after_inaccessible_or_exited_process(self):
        denied, exited, own = [
            Mock(pid=pid, info={"name": "ChatGPT.exe"}) for pid in (10, 20, 30)
        ]
        denied.username.side_effect = psutil.AccessDenied(10)
        exited.username.side_effect = psutil.NoSuchProcess(20)
        own.username.return_value = "Lab\\Current"
        with (
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop.psutil.Process") as current,
            patch(
                "bridge.desktop.psutil.process_iter", return_value=[denied, exited, own]
            ),
        ):
            current.return_value.username.return_value = "LAB\\current"
            self.assertEqual(running_pid(Path("chatgpt.exe")), 30)

    def test_windows_codex_cli_does_not_block_desktop_with_same_name(self):
        app = Path("Desktop/Codex.exe").absolute()
        cli = Mock(pid=102, info={"name": "codex.exe"})
        cli.username.return_value = "user"
        cli.exe.return_value = str(app.parent / "resources/codex.exe")
        with (
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop.psutil.Process") as current,
            patch("bridge.desktop.psutil.process_iter", return_value=[cli]),
        ):
            current.return_value.username.return_value = "user"
            self.assertIsNone(running_pid(app))
            cli.exe.return_value = str(app)
            self.assertEqual(running_pid(app), cli.pid)

    @unittest.skipUnless(sys.platform == "win32", "Windows process ownership")
    def test_windows_native_account_detection(self):
        # No Desktop installation needed: the current interpreter is a known
        # live executable in the runner's account.
        current = psutil.Process()
        pid = running_pid(Path(current.name()))
        self.assertIsNotNone(pid)
        self.assertEqual(
            psutil.Process(pid).username().casefold(), current.username().casefold()
        )
