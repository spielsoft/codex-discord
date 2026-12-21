"""Launch selection only. Never start a real desktop or modify its environment."""

import os
import struct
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
    def alias_data(app, family="OpenAI.Codex_2p2nqsd0c76g0", app_id="App"):
        fields = [family, f"{family}!{app_id}", str(app), "0", ""]
        payload = "\0".join(fields).encode("utf-16-le")
        return struct.pack("<IH2xI", 0x8000001B, len(payload) + 4, 3) + payload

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
            ["app-server", "--listen", "unix://"],
            ["app-server", "--print-startup-config"],
        ):
            self.assertIsNone(desktop_args(["codex", *other]))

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
        alias = base / "Microsoft/WindowsApps/chatgpt-desktop.exe"
        cache = base / "OpenAI/Codex/bin"
        with (
            patch.dict(
                os.environ, SystemRoot=str(base), LOCALAPPDATA=str(base), clear=True
            ),
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop.subprocess.run") as query,
            patch("bridge.desktop._alias_data") as link,
            patch("bridge.desktop._registered_package") as package,
            patch("bridge.desktop._store_runtime") as runtime,
        ):
            for version in ("1", "2"):
                root = base / f"OpenAI.Codex_{version}.0.0.0_x64__2p2nqsd0c76g0"
                app = root / "app/ChatGPT.exe"
                bundle = root / "app/resources/codex.exe"
                bundle.parent.mkdir(parents=True)
                bundle.write_text(version)
                link.return_value = self.alias_data(app)
                package.return_value = root
                cli = cache / ("build-" + version) / "codex.exe"
                cli.parent.mkdir(parents=True)
                for path in (app, cli):
                    path.write_text(version)
                    path.chmod(0o755)
                runtime.return_value = cli
                gui, env = settings(None, None, adapter)
                runtime.assert_called_with(bundle, cache)
                self.assertEqual(gui, alias)
                self.assertEqual(env[NATIVE], str(cli))
                if version == "1":
                    old = app, cli
            self.assertEqual(settings(*old, adapter)[1][NATIVE], str(old[1]))
            self.assertEqual(settings(alias, cli, adapter)[0], alias)
            query.assert_not_called()
            link.return_value = None
            query.return_value.stdout = str(root) + "\r\n"
            with self.assertRaisesRegex(BridgeError, "alias"):
                settings(None, None, adapter)
            # Earlier Store packages predate the ChatGPT alias and CLI cache.
            legacy = base / "legacy/app/Codex.exe"
            bundled = legacy.parent / "resources/codex.exe"
            bundled.parent.mkdir(parents=True)
            for path in (legacy, bundled):
                path.touch()
                path.chmod(0o755)
            query.return_value.stdout = str(legacy.parent.parent)
            gui, env = settings(None, None, adapter)
            self.assertEqual((gui, env[NATIVE]), (legacy, str(bundled)))

    def test_store_rejects_spoofed_alias_before_selecting_a_runtime(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        app = base / "OpenAI.Codex_1.0.0.0_x64__2p2nqsd0c76g0/app/ChatGPT.exe"
        app.parent.mkdir(parents=True)
        app.touch()
        alias = base / "Microsoft/WindowsApps/chatgpt-desktop.exe"
        with (
            patch.dict(os.environ, LOCALAPPDATA=str(base), clear=True),
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop._alias_data") as link,
            patch(
                "bridge.desktop._registered_package", return_value=app.parent.parent
            ) as package,
            patch("bridge.desktop._store_runtime") as runtime,
        ):
            root = app.parent.parent
            for data, registered in (
                (b"bad", root),
                (self.alias_data(app)[:-2], root),
                (self.alias_data(app, family="OpenAI.Codex_other"), root),
                (self.alias_data(app, app_id="Other"), root),
                (self.alias_data(app.with_name("Other.exe")), root),
                (self.alias_data(app), base / "different"),
            ):
                link.return_value = data
                package.return_value = registered
                for args in ((None, None), (alias, base / "codex.exe")):
                    with self.assertRaisesRegex(BridgeError, "alias"):
                        settings(*args, base / "adapter.exe")
            runtime.assert_not_called()

    def test_windows_gui_cannot_be_its_own_runtime(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop.executable", side_effect=lambda p: p.resolve()),
            self.assertRaisesRegex(BridgeError, "Codex executable"),
        ):
            settings(Path("Codex.exe"), Path("app/../Codex.exe"), Path("adapter.exe"))

    def test_windows_finds_current_user_after_inaccessible_or_exited_process(self):
        base = Path.cwd()
        alias = base / "Microsoft/WindowsApps/chatgpt-desktop.exe"
        app = base / "old/app/ChatGPT.exe"
        denied, exited, own = [
            Mock(pid=pid, info={"name": "ChatGPT.exe"}) for pid in (10, 20, 30)
        ]
        denied.username.side_effect = psutil.AccessDenied(10)
        exited.username.side_effect = psutil.NoSuchProcess(20)
        own.username.return_value = "Lab\\Current"
        own.exe.return_value = str(app)
        own.cmdline.return_value = ["ChatGPT.exe"]
        helper = Mock(pid=5, info={"name": "ChatGPT.exe"})
        helper.username.return_value = "Lab\\Current"
        helper.exe.return_value = str(app)
        helper.cmdline.return_value = ["ChatGPT.exe", "--type=utility"]
        cli = Mock(pid=6, info={"name": "codex.exe"})
        cli.username.return_value = "Lab\\Current"
        unrelated = Mock(pid=7, info={"name": "ChatGPT.exe"})
        unrelated.username.return_value = "Lab\\Current"
        unrelated.exe.return_value = str(base / "other/ChatGPT.exe")
        unrelated.cmdline.return_value = ["ChatGPT.exe"]
        processes = [helper, cli, unrelated, denied, exited]
        with (
            patch.dict(os.environ, LOCALAPPDATA=str(base)),
            patch.object(sys, "platform", "win32"),
            patch("bridge.desktop._store_process", side_effect={5, 30}.__contains__),
            patch("bridge.desktop.psutil.Process") as current,
            patch("bridge.desktop.psutil.process_iter", return_value=processes),
        ):
            current.return_value.username.return_value = "LAB\\current"
            self.assertIsNone(running_pid(alias))
            self.assertIsNone(running_pid(app))
            processes.append(own)
            self.assertEqual(running_pid(app), 30)
            self.assertEqual(running_pid(alias), 30)

    def test_windows_codex_cli_does_not_block_desktop_with_same_name(self):
        app = Path("Desktop/Codex.exe").absolute()
        cli = Mock(pid=102, info={"name": "codex.exe"})
        cli.username.return_value = "user"
        cli.cmdline.return_value = [str(app)]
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
        pid = running_pid(Path(current.exe()))
        self.assertIsNotNone(pid)
        self.assertEqual(
            psutil.Process(pid).username().casefold(), current.username().casefold()
        )
