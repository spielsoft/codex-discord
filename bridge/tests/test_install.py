"""Installer contracts: no access to the account's plugins, shortcuts or credentials."""

import contextlib
import importlib.util
import io
import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bridge.__main__ import local_command, parse
from bridge.codex import BridgeError
from bridge.shortcut import ICONS, mac_shortcut, windows_shortcut
from bridge.storage import store

from bridge import REPO_ROOT, desktop, shortcut, windows_launcher

PLUGIN = REPO_ROOT / "plugins/codex-discord"
spec = importlib.util.spec_from_file_location(
    "setup_bridge", PLUGIN / "setup_bridge.py"
)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class Installer(unittest.TestCase):
    def setUp(self):
        self.base = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "space ' here"
        )
        self.base.mkdir(mode=0o700)

    def test_reject_then_repair_mismatched_runtime_paths(self):
        record = self.base / "runtime.json"
        with (
            patch.object(setup, "build") as build,
            patch.object(setup, "verify"),
        ):
            env = setup.prepare(self.base, codex=self.base / "cli")
            original = json.loads(record.read_text())
            for field in ("python", "command"):
                wrong = {**original, field: str(self.base / "wrong")}
                record.write_text(json.dumps(wrong))
                with self.assertRaisesRegex(RuntimeError, "unhealthy"):
                    setup.prepare(self.base, check=True)
                self.assertEqual(json.loads(record.read_text()), wrong)
                self.assertEqual(setup.prepare(self.base), env)
                self.assertEqual(json.loads(record.read_text()), original)
            build.assert_called_once()

    @unittest.skipUnless(os.name == "posix", "Unix permissions")
    def test_nonprivate_or_linked_install_root_rejected_before_execution(self):
        alias = self.base.parent / "alias"
        alias.symlink_to(self.base)
        with (
            patch.object(setup, "build"),
            patch.object(setup, "verify") as verify,
        ):
            setup.prepare(self.base)
            self.base.chmod(0o755)
            for check in (False, True):
                with self.assertRaisesRegex(RuntimeError, "private"):
                    setup.prepare(self.base, check=check)
            self.base.chmod(0o700)
            with self.assertRaisesRegex(RuntimeError, "private"):
                setup.prepare(alias)
            verify.assert_not_called()

    def test_install_and_launcher_diagnostics_escape_unsupported_text(self):
        path = self.base / "测试"
        args = SimpleNamespace(
            check=True,
            no_desktop=False,
            app=None,
            runtime=None,
            codex=None,
            store=False,
        )
        with (
            patch.object(setup, "prepare", return_value=path),
            patch.object(sys, "platform", "darwin"),
            patch.object(
                desktop, "settings", return_value=(path, {desktop.NATIVE: path})
            ),
            patch.object(desktop, "running_pid", return_value=None),
            patch.object(shortcut, "mac_shortcut", return_value=path),
        ):
            for entry, argv in (
                (lambda: setup.install(args), []),
                (desktop.launch, ["--check"]),
                (shortcut.main, ["--app", str(path)]),
            ):
                with (
                    self.subTest(entry=entry),
                    patch.object(sys, "argv", ["fixture", *argv]),
                    io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as output,
                    contextlib.redirect_stdout(output),
                    io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as errors,
                    contextlib.redirect_stderr(errors),
                ):
                    entry()
                    self.assertEqual(errors.errors, "backslashreplace")
                    output.flush()
                    self.assertIn(rb"\u6d4b\u8bd5", output.buffer.getvalue())

    def test_repeat_install_repair_and_failed_upgrade(self):
        with (
            patch.object(setup, "build") as build,
            patch.object(setup, "verify") as verify,
        ):
            first = setup.prepare(self.base)
            self.assertEqual(setup.prepare(self.base), first)
            build.assert_called_once()
            verify.side_effect = FileNotFoundError
            with self.assertRaisesRegex(RuntimeError, "unhealthy"):
                setup.prepare(self.base, check=True)
            build.assert_called_once()
            second = setup.prepare(self.base)
            self.assertNotEqual(first, second)
            self.assertTrue(first.exists())
            manifest = self.base / "runtime.json"
            old = manifest.read_bytes()
            verify.reset_mock(side_effect=True)
            build.side_effect = RuntimeError("offline")
            with (
                patch.object(setup, "revision", return_value="new"),
                self.assertRaisesRegex(RuntimeError, "offline"),
            ):
                setup.prepare(self.base)
            self.assertEqual(manifest.read_bytes(), old)
            self.assertEqual(setup.prepare(self.base, check=True), second)
            self.assertEqual(set(self.base.glob("env-*")), {first, second})

    def test_installer_retains_selected_cli_for_both_commands_and_refreshes(self):
        base = self.base / ".codex-discord"
        first = self.base / "first.exe"
        second = self.base / "second.exe"
        for path in (first, second):
            path.touch()
            path.chmod(0o755)
        with (
            patch.object(setup, "build") as build,
            patch.object(setup, "verify"),
            patch.object(Path, "home", return_value=self.base),
            patch.dict(os.environ, PATH="", CODEX_DISCORD_CODEX=""),
            patch("bridge.__main__.subprocess.call", return_value=0) as run,
            patch("bridge.relay.child_process") as launch,
            patch("bridge.relay.windows_job"),
            patch("bridge.relay.wait_for_listener"),
        ):
            env = setup.prepare(base, codex=first)
            with patch.object(sys, "prefix", str(env)):
                local_command(parse(["serve"]), self.base)
                server = launch if os.name == "nt" else run
                self.assertEqual(server.call_args.args[0][0], str(first))
                setup.prepare(base, codex=second)
                build.assert_called_once()
                record = json.loads((base / "runtime.json").read_text())
                self.assertEqual(record["codex"], str(second))
                store(self.base / "server-46137.key", "fixture")
                args = parse(["local", "--project", str(self.base)])
                local_command(args, self.base)
                command = run.call_args.args[0]
                self.assertEqual(command[0], str(second))
                if os.name == "nt":
                    self.assertEqual(
                        command[command.index("--cd") + 1], str(args.project)
                    )
                os.environ["CODEX_DISCORD_CODEX"] = str(first)
                local_command(args, self.base)
                self.assertEqual(run.call_args.args[0][0], str(first))
                os.environ["CODEX_DISCORD_CODEX"] = str(self.base / "missing")
                with self.assertRaisesRegex(BridgeError, "CODEX_DISCORD_CODEX"):
                    local_command(args, self.base)
                os.environ["CODEX_DISCORD_CODEX"] = ""
                second.unlink()
                with (
                    patch("bridge.__main__.shutil.which", return_value="unrelated"),
                    self.assertRaisesRegex(BridgeError, "Rerun the installer"),
                ):
                    local_command(args, self.base)

    def test_failed_verification_reports_safe_cause(self):
        for results, reason in (
            (
                [
                    subprocess.CalledProcessError(
                        1, ["python"], stderr=b"Bridge version mismatch.\n"
                    )
                ],
                "version mismatch",
            ),
            (
                [
                    None,
                    subprocess.CalledProcessError(
                        1, ["pip"], output=b"private details"
                    ),
                ],
                "pip check",
            ),
        ):
            with (
                self.subTest(reason=reason),
                patch.object(setup.subprocess, "run", side_effect=results),
                self.assertRaisesRegex(RuntimeError, reason) as error,
            ):
                setup.verify(self.base, "fixture")
            self.assertNotIn("private details", str(error.exception))

    def test_check_reports_existing_environment_to_diagnose_dependencies(self):
        with patch.object(setup, "build"):
            env = setup.prepare(self.base)
        error = subprocess.CalledProcessError(1, ["pip"], output=b"private details")
        with (
            patch.object(setup.subprocess, "run", side_effect=[None, error]),
            self.assertRaisesRegex(RuntimeError, "pip check") as failure,
        ):
            setup.prepare(self.base, check=True)
        self.assertIn(str(setup.binary(env, "python")), str(failure.exception))
        self.assertNotIn("private details", str(failure.exception))

    def test_store_shortcut_passes_no_versioned_paths(self):
        args = SimpleNamespace(
            check=False,
            no_desktop=False,
            app=None,
            runtime=None,
            codex=self.base / "app/resources/codex.exe",
            store=True,
        )
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(setup, "WINDOWS", True),
            patch.object(setup, "prepare", return_value=self.base),
            patch.object(setup.subprocess, "run") as run,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            setup.install(args)
        check, shortcut = run.call_args_list
        self.assertEqual(check.args[0][1:], ["--check"])
        self.assertEqual(shortcut.args[0][1:], ["-I", "-m", "codex_discord.shortcut"])

    def test_desktop_failure_does_not_fail_cli_install(self):
        args = SimpleNamespace(
            check=False,
            no_desktop=False,
            app=self.base / "app",
            runtime=self.base / "codex",
            codex=None,
            store=False,
        )
        for stage in (0, 1):
            failure = subprocess.CalledProcessError(1, ["fixture"])
            with (
                self.subTest(stage=stage),
                patch.object(setup, "prepare", return_value=self.base),
                patch.object(
                    setup.subprocess, "run", side_effect=[None] * stage + [failure]
                ) as run,
                contextlib.redirect_stderr(io.StringIO()) as warning,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                setup.install(args)
            self.assertEqual(run.call_count, stage + 1)
            self.assertIn("CLI ready", warning.getvalue())
            self.assertIn("shortcut", warning.getvalue().lower())

    @unittest.skipUnless(os.getenv("BRIDGE_TEST_INSTALL"), "requires wheel access")
    def test_build_reuse_and_repair_real_environment(self):
        outside = self.base / "outside"
        self.enterContext(
            patch.dict(
                os.environ,
                PIP_PYTHON=str(self.base / "nonexistent"),
                PIP_TARGET=str(outside),
                PIP_NO_DEPS="1",
                PIP_DRY_RUN="1",
                PIP_CONSTRAINT=str(self.base / "no-constraints"),
            )
        )
        first = setup.prepare(self.base)
        self.assertEqual(setup.prepare(self.base), first)
        python = setup.binary(first, "python")
        python.rename(python.with_suffix(".offline"))
        with self.assertRaisesRegex(RuntimeError, "unhealthy"):
            setup.prepare(self.base, check=True)
        repaired = setup.prepare(self.base)
        self.assertNotEqual(first, repaired)
        self.assertEqual(setup.prepare(self.base, check=True), repaired)
        self.assertFalse(outside.exists())

    @unittest.skipUnless(os.name == "posix", "macOS shell wrapper")
    def test_finder_shortcut_forwards_absolute_paths(self):
        fake = self.base / "codex-discord-desktop"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        fake.chmod(0o755)
        options = ["--app", str(self.base / "ChatGPT.app")]
        dest = mac_shortcut(self.base, self.base, options)
        contents = dest / "Contents"
        plist = contents / "Info.plist"
        info = plistlib.loads(plist.read_bytes())
        icon = contents / "Resources" / info.pop("CFBundleIconFile")
        self.assertEqual(icon.read_bytes(), (ICONS / "launcher.icns").read_bytes())
        # A pre-icon installation should acquire both the resource and the key.
        icon.unlink()
        plist.write_bytes(plistlib.dumps(info))
        self.assertEqual(dest, mac_shortcut(self.base, self.base, options))
        self.assertEqual(
            plistlib.loads(plist.read_bytes())["CFBundleIconFile"], icon.name
        )
        self.assertTrue(icon.read_bytes().startswith(b"icns"))
        launch = contents / "MacOS" / info["CFBundleExecutable"]
        # On success the Finder wrapper deliberately doesn't show a terminal.
        subprocess.run(["/bin/sh", "-n", launch], check=True)
        self.assertIn(shlex.join([str(fake), *options]), launch.read_text())
        self.assertTrue(os.access(launch, os.X_OK))
        subprocess.run([launch], check=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps({}))
        with self.assertRaisesRegex(RuntimeError, "unrelated"):
            mac_shortcut(self.base, self.base, options)

    @unittest.skipUnless(os.name == "nt", "Windows Shell Link")
    def test_windows_shortcut(self):
        from win32com.client import Dispatch

        launcher = shortcut.windows_launcher(self.base)
        options = ["--app", sys.executable, "--runtime", str(self.base / "codex.exe")]
        dest, _ = windows_shortcut(self.base, self.base, launcher, options)
        updated, _ = windows_shortcut(self.base, self.base, launcher, options)
        self.assertEqual(dest, updated)
        link = Dispatch("WScript.Shell").CreateShortcut(str(dest))
        self.assertEqual(
            Path(link.TargetPath), Path(sys._base_executable).with_name("pythonw.exe")
        )
        args = ["-I", "-S", "-B", str(self.base / "windows_launcher.py")]
        self.assertEqual(link.Arguments, subprocess.list2cmdline(args + options))
        icon, index = link.IconLocation.rsplit(",", 1)
        self.assertEqual(Path(icon), self.base / "launcher.ico")
        self.assertEqual(Path(icon).read_bytes(), (ICONS / "launcher.ico").read_bytes())
        self.assertEqual(int(index), 0)

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_saved_shortcut_follows_private_environment_changes(self):
        from win32com.client import Dispatch

        marker = self.base / "ran.txt"
        # Stand in for the GUI using a venv Python that records its own path.
        code = "import sys; from pathlib import Path; Path(sys.argv[1]).write_text(sys.executable)"
        options = ["-I", "-B", "-c", code, str(marker)]
        launcher = shortcut.windows_launcher(self.base)
        dest, _ = windows_shortcut(self.base, self.base, launcher, options)
        link = Dispatch("WScript.Shell").CreateShortcut(str(dest))
        for name in ("env-old", "env-new"):
            env = self.base / name
            venv.create(env)
            gui = setup.binary(env, "codex-discord-gui")
            shutil.copyfile(setup.binary(env, "pythonw"), gui)
            record = {"environment": str(env), **setup.commands(env)}
            setup.publish(self.base / "runtime.json", record)
            subprocess.run(
                subprocess.list2cmdline([link.TargetPath]) + " " + link.Arguments,
                cwd=self.base,
                timeout=10,
                check=True,
            )
            self.assertEqual(Path(marker.read_text()).parent, gui.parent)

        with (
            patch.object(
                windows_launcher, "__file__", str(self.base / "windows_launcher.py")
            ),
            patch.object(subprocess, "call") as call,
        ):
            for invalid in (
                self.base.parent / "env-elsewhere",
                self.base / "env-new/../env-old",
                self.base / "env-old.",
            ):
                setup.publish(
                    self.base / "runtime.json",
                    {"environment": str(invalid), **setup.commands(invalid)},
                )
                with self.assertRaises(ValueError):
                    windows_launcher.launch()
            call.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows Shell Link")
    def test_windows_upgrade_refreshes_shortcuts_without_pinning(self):
        from win32com.client import Dispatch
        from win32com.shell import shell, shellcon

        programs = self.base / "Programs"
        desktop = self.base / "Redirected Desktop"
        taskbar = (
            self.base / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
        )
        for folder in (programs, desktop, taskbar):
            folder.mkdir(parents=True)
        folders = {
            shellcon.CSIDL_PROGRAMS: str(programs),
            shellcon.CSIDL_DESKTOPDIRECTORY: str(desktop),
            shellcon.CSIDL_APPDATA: str(self.base),
        }
        self.enterContext(
            patch.object(
                shell,
                "SHGetFolderPath",
                side_effect=lambda _, key, *_rest: folders[key],
            )
        )
        self.enterContext(patch.object(sys, "argv", ["shortcut"]))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        name = "ChatGPT with Discord.lnk"
        first = self.base / "env-old/Scripts"
        second = self.base / "env-new/Scripts"
        with (
            patch.object(sys, "executable", str(first / "python.exe")),
            self.assertRaisesRegex(SystemExit, "private bridge"),
        ):
            shortcut.main()
        self.assertFalse((self.base / "windows_launcher.py").exists())
        setup.publish(
            self.base / "runtime.json",
            {"environment": str(first.parent), **setup.commands(first.parent)},
        )
        prefix = subprocess.list2cmdline(
            ["-I", "-S", "-B", str(self.base / "windows_launcher.py")]
        )
        pythonw = Path(sys._base_executable).with_name("pythonw.exe")
        with (
            patch.object(sys, "executable", str(first / "python.exe")),
            patch.object(
                sys, "argv", ["shortcut", "--app", "old.exe", "--runtime", "codex.exe"]
            ),
        ):
            shortcut.main()
        self.assertTrue((programs / name).is_file())
        self.assertTrue((desktop / name).is_file())
        self.assertFalse((taskbar / name).exists())
        # A pin from an older installation points directly into the old environment.
        ws = Dispatch("WScript.Shell")
        old = ws.CreateShortcut(str(taskbar / name))
        old.Description = shortcut.BUNDLE
        old.TargetPath = str(first / "codex-discord-gui.exe")
        old.Arguments = "--app old.exe --runtime codex.exe"
        old.Save()
        self.enterContext(patch.object(sys, "executable", str(second / "python.exe")))
        options = ["--app", "new.exe", "--runtime", "codex.exe"]
        with patch.object(sys, "argv", ["shortcut", *options]):
            shortcut.main()
        for folder in (programs, desktop, taskbar):
            link = ws.CreateShortcut(str(folder / name))
            self.assertEqual(Path(link.TargetPath), pythonw)
            self.assertEqual(
                link.Arguments, prefix + " " + subprocess.list2cmdline(options)
            )

        # A custom pin keeps its options even when the Desktop link is unrelated.
        pin = ws.CreateShortcut(str(taskbar / name))
        pin.Arguments = prefix + " --app custom.exe --runtime codex.exe"
        pin.Save()
        foreign = ws.CreateShortcut(str(desktop / name))
        foreign.Description = "other"
        foreign.Save()
        original = (desktop / name).read_bytes()
        with (
            patch.object(sys, "executable", str(first / "python.exe")),
            contextlib.redirect_stderr(io.StringIO()) as warning,
        ):
            shortcut.main()
        self.assertIn(str(desktop), warning.getvalue())
        self.assertEqual((desktop / name).read_bytes(), original)
        refreshed = ws.CreateShortcut(str(taskbar / name))
        self.assertEqual(refreshed.Arguments, pin.Arguments)
        self.assertEqual(Path(refreshed.TargetPath), pythonw)

        # A reassigned launcher can still carry the old description.
        pin.TargetPath = sys.executable
        pin.Save()
        with self.assertRaisesRegex(RuntimeError, "unrelated"):
            windows_shortcut(
                taskbar, self.base, (pythonw, prefix), [], location="Taskbar"
            )
        shutil.copyfile(desktop / name, programs / name)
        with self.assertRaisesRegex(SystemExit, "Start menu"):
            shortcut.main()

    def bootstrap(self, *, app=None, **env):
        # Never call a real Codex install. Its JSON response names a disposable
        # plugin whose setup reports which interpreter and flags it received.
        (self.base / "setup_bridge.py").write_text(
            'import sys; print("selected:", sys.executable, *sys.argv[1:])'
        )
        fixture = self.base / "cli.py"
        fixture.write_text("""
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert args[-1] == "--json"
if args[1:3] == ["marketplace", "add"]:
    # Shapes returned by Codex for local and GitHub marketplace installs.
    if os.environ.get("REMOTE"):
        assert args[3] == "https://github.com/SpielSoft/codex-discord.git"
    else:
        assert Path(args[3]).resolve() == Path(__file__).parent.resolve()
    if os.environ.get("CONFLICT"):
        sys.exit("Error: marketplace 'codex-discord' is already added from a different source; remove it before adding this source")
    obj = dict(marketplaceName="codex-discord", installedRoot=str(Path(__file__).parent),
               alreadyAdded=bool(os.environ.get("REPEAT")))
else:
    assert args == ["plugin", "add", "codex-discord@codex-discord", "--json"]
    obj = dict(pluginId=args[2], name="codex-discord", marketplaceName="codex-discord",
               version="0.10.0", installedPath=str(Path(__file__).parent), authPolicy="ON_USE")
obj.pop(os.environ.get("OMIT"), None)
if os.environ.get("INVALID") in obj:
    obj[os.environ["INVALID"]] = ["wrong"]
print(json.dumps(obj))
""")
        if os.name == "nt":
            cli = self.base / "fixture.cmd"
            cli.write_text(f'@"{sys.executable}" "{fixture}" %*\n')
            args = [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(REPO_ROOT / "install.ps1"),
                "-Local",
                str(self.base),
                "-NoDesktop",
            ]
        else:
            cli = self.base / "fixture"
            # A regression must never fall back to the user's bundled CLI.
            if app:
                fallback = self.base / "codex"
                fallback.write_text("#!/bin/sh\nexit 9\n")
                fallback.chmod(0o755)
                cli = (
                    app
                    / "Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
                )
                cli.parent.mkdir(parents=True)
            cli.write_text(
                "#!/bin/sh\nexec "
                + shlex.join([sys.executable, str(fixture)])
                + ' "$@"\n'
            )
            cli.chmod(0o755)
            args = [
                "/bin/sh",
                str(REPO_ROOT / "install.sh"),
                "--local",
                str(self.base),
                *(["--app", str(app)] if app else ["--no-desktop"]),
            ]
        if env.get("REMOTE"):
            pos = args.index("-Local" if os.name == "nt" else "--local")
            del args[pos : pos + 2]
        return subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=25,
            env={
                **os.environ,
                "CODEX_DISCORD_CODEX": str(cli),
                "CODEX_DISCORD_PYTHON": sys.executable,
                **env,
            },
        )

    def test_native_installer_uses_codex_json_and_protects_other_sources(self):
        result = self.bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("selected:", result.stdout)
        self.assertIn("--no-desktop", result.stdout)
        self.assertIn("--codex " + str(self.base / "fixture"), result.stdout)
        conflict = self.bootstrap(CONFLICT="1")
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("different source", conflict.stderr)
        self.assertNotIn("selected:", conflict.stdout)
        for remote in ("", "1"):
            for repeat in ("", "1"):
                result = self.bootstrap(REMOTE=remote, REPEAT=repeat)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("selected:", result.stdout)

    def test_unknown_codex_json_stops_before_setup(self):
        for field in ("marketplaceName", "pluginId", "installedPath"):
            for case in ("OMIT", "INVALID"):
                with self.subTest(field=field, case=case):
                    result = self.bootstrap(**{case: field})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Check Codex version", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertNotIn("selected:", result.stdout)

    @unittest.skipUnless(os.name == "posix", "POSIX discovery")
    def test_custom_mac_bundle_supplies_cli_before_path(self):
        app = self.base / "Custom ChatGPT.app"
        result = self.bootstrap(app=app, CODEX_DISCORD_CODEX="", PATH=str(self.base))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--codex " + str(app / "Contents"), result.stdout)

    @unittest.skipUnless(os.name == "posix", "POSIX discovery")
    def test_bundled_first_then_default_or_actionable_failure(self):
        runtime = (
            self.base / "codex-runtimes/codex-primary-runtime/dependencies/python/bin"
        )
        runtime.mkdir(parents=True)
        default = self.base / "python"
        default.symlink_to(sys.executable)
        env = {
            "XDG_CACHE_HOME": str(self.base),
            "CODEX_DISCORD_PYTHON": "",
            "PATH": str(self.base),
        }
        result = self.bootstrap(**env)
        self.assertIn(str(default), result.stdout, result.stderr)
        (runtime / "python3").symlink_to(sys.executable)
        result = self.bootstrap(**env)
        self.assertIn(str(runtime / "python3"), result.stdout, result.stderr)
        empty = self.base / "empty"
        result = self.bootstrap(**dict(env, XDG_CACHE_HOME=str(empty), PATH=str(empty)))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Python 3.11+", result.stderr)
