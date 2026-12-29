"""Opt-in, single-launch Desktop integration. Never edit the app or user profile."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

import psutil

from .codex import BridgeError
from .discovery import listener
from .shortcut import configure_output

NATIVE = "CODEX_DISCORD_NATIVE_CLI"


def executable(path):
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise BridgeError("Expected an absolute path to an installed executable.")
    return path.resolve(strict=True)


def store_paths():
    """Find this account's current Store package, never a CLI on PATH."""
    error = BridgeError(
        "Cannot locate the installed Codex Store app and its runtime. "
        "Rerun the installer, or supply both -App and -Runtime."
    )
    root = Path(os.environ.get("SystemRoot", ""))
    if not root.is_absolute():
        raise error
    powershell = root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    query = (
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
        "Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | "
        "Select-Object -First 1 -ExpandProperty InstallLocation"
    )
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", query],
            check=True,
            capture_output=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=15,
        )
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise error from None
    base = Path(result.stdout.strip()) / "app"
    cli = base / "resources/codex.exe"
    if base.is_absolute() and cli.is_file():
        for name in ("ChatGPT.exe", "Codex.exe"):
            if (base / name).is_file():
                return base / name, cli
    raise error


def settings(app, cli, entry):
    keys = (
        "CODEX_CLI_PATH",
        "CODEX_APP_SERVER_WS_URL",
        "CODEX_APP_SERVER_USE_LOCAL_DAEMON",
        NATIVE,
    )
    if any(os.environ.get(key) for key in keys) or (
        sys.platform == "darwin"
        and any(
            subprocess.run(
                ["/bin/launchctl", "getenv", key], check=False, capture_output=True
            ).stdout.strip()
            for key in keys
        )
    ):
        raise BridgeError(
            "Existing Codex startup override detected. Leave it unchanged."
        )
    if sys.platform == "darwin":
        app = app or Path("/Applications/ChatGPT.app")
        executable(app / "Contents/MacOS/ChatGPT")
        cli = (
            cli
            or app / "Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
        )
    elif sys.platform == "win32":
        if app is None and cli is None:
            app, cli = store_paths()
        if not app or not cli:
            raise BridgeError(
                "Supply --app and --runtime from the installed desktop app."
            )
        app = executable(app)
    else:
        raise BridgeError("Desktop launch is available on macOS and Windows.")
    native, adapter = executable(cli), executable(entry)
    if native in (app, adapter) or native.name.lower() not in ("codex", "codex.exe"):
        raise BridgeError("Choose the desktop app's own Codex executable.")
    return app, {"CODEX_CLI_PATH": str(adapter), NATIVE: str(native)}


def running_pid(app):
    """Only a Desktop instance owned by the launcher's account blocks startup."""
    mac = sys.platform == "darwin"
    name = "chatgpt" if mac else app.name.casefold()
    owner = os.getuid() if mac else psutil.Process().username().casefold()
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").casefold() != name:
            continue
        try:
            user = process.uids().real if mac else process.username().casefold()
            # Windows Desktop and its bundled command-line client may both
            # be called Codex.exe. Only the GUI executable blocks launch.
            if not mac and name == "codex.exe" and Path(process.exe()) != app:
                continue
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            # Another login may be inaccessible, or the app may just have quit.
            continue
        if user == owner:
            return process.pid
    return None


def launch():
    configure_output()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--app", type=Path, help="ChatGPT.app or the Windows app executable"
    )
    parser.add_argument("--runtime", type=Path, help="Bundled Codex executable")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check paths and this account's Desktop process without launching",
    )
    args = parser.parse_args()
    entry = (
        Path(sys.argv[0])
        .absolute()
        .with_name(
            "codex-discord-runtime.exe" if os.name == "nt" else "codex-discord-runtime"
        )
    )
    try:
        app, overrides = settings(args.app, args.runtime, entry)
        try:
            pid = running_pid(app)
        except (OSError, psutil.Error) as exc:
            raise BridgeError(
                "Cannot check this account's running apps. Run the launcher from your own terminal."
            ) from exc
        running = (
            f"Desktop is already running in this account (PID {pid})." if pid else None
        )
        if args.check:
            print(f"Desktop: {app}\nRuntime: {overrides[NATIVE]}\nAdapter: {entry}")
            print(running or "No running Desktop detected in this account.")
            print("No app launched or conversation attached.")
            return 0
        if running:
            raise BridgeError(
                f"{running} Quit this copy of ChatGPT before a shared launch."
            )
        if sys.platform == "darwin":
            command = ["/usr/bin/open", "-a", str(app)]
            for key, value in overrides.items():
                command.extend(["--env", f"{key}={value}"])
            subprocess.run(command, check=True)
        else:
            subprocess.Popen([str(app)], env={**os.environ, **overrides})
        print(
            "Launch requested. Use bridge check inside the intended conversation to verify sharing."
        )
        return 0
    except BridgeError as exc:
        sys.exit(str(exc))


def gui():
    """Windows shortcuts have no console for startup diagnostics."""
    if sys.platform != "win32":
        return launch()
    try:
        return launch()
    except (SystemExit, OSError, subprocess.CalledProcessError) as exc:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, str(exc), "ChatGPT with Discord", 0x30)
        return 1


def desktop_args(argv):
    """Only adapt an ordinary stdio server, never CLI tools or another listener."""
    if listener(argv) != "stdio://":
        return None
    args = argv[argv.index("app-server") + 1 :]
    if args and not args[0].startswith("-"):
        return None
    # The native parser also accepts options before a helper subcommand.
    # Adding a listener to a proxy or daemon command breaks its own transport.
    words = iter(args)
    for word in words:
        if word in (
            "-c",
            "--config",
            "--enable",
            "--disable",
            "--log-dir",
            "--cloud-skills-snapshot",
            "--startup-client-info",
            "--code-mode-host",
            "--forced-login-method",
            "--listen",
        ):
            next(words, None)
        elif word == "--mcp-launch-cwd":
            next(words, None)
            next(words, None)
        elif word in ("daemon", "proxy", "generate-ts", "generate-json-schema", "help"):
            return None
    if any(
        arg
        in (
            "--help",
            "-h",
            "--version",
            "--print-startup-config",
            "--startup-sign-out",
            "--startup-oauth",
        )
        for arg in args
    ):
        return None
    args = list(argv[1:])
    if "--listen" in args:
        index = args.index("--listen")
        del args[index : index + 2]
    return [arg for arg in args if arg not in ("--listen=stdio://", "--stdio")]


def helper_runtime():
    """Child tools may invoke the wrapper again without the one-launch variable."""
    configured = os.environ.get("CODEX_APP_RUNTIME_CLI_PATH")
    if configured and Path(configured).name.lower() in ("codex", "codex.exe"):
        return executable(Path(configured))
    # Some helpers filter out custom environment variables. Follow only the
    # current process chain, never a bare codex command from the project PATH.
    pid = os.getppid()
    seen = set()
    try:
        while pid > 1 and pid not in seen:
            seen.add(pid)
            parent = psutil.Process(pid)
            if parent.name().lower() in ("codex", "codex.exe"):
                return executable(Path(parent.exe()))
            pid = parent.ppid()
    except (psutil.Error, OSError) as exc:
        raise BridgeError(
            "Cannot identify the helper's parent Codex executable."
        ) from exc
    raise BridgeError("No native Codex runtime available for this desktop helper.")


def runtime():
    # Called by Desktop. No log of the command line, environment or message stream.
    try:
        startup = os.environ.pop(NATIVE, None)
        native = executable(Path(startup)) if startup else helper_runtime()
        if native == Path(sys.argv[0]).resolve():
            raise BridgeError("Recursive runtime selection.")
        os.environ.pop("CODEX_CLI_PATH", None)
        os.environ["CODEX_APP_RUNTIME_CLI_PATH"] = str(native)
        args = desktop_args(sys.argv) if startup else None
        if args is None:
            if os.name == "nt":
                return subprocess.call([str(native), *sys.argv[1:]])
            os.execv(str(native), [str(native), *sys.argv[1:]])
        from .relay import serve

        serve([str(native), *args])
    except BridgeError as exc:
        sys.exit(str(exc))
    except Exception as exc:  # noqa: BLE001 - never log the private transport
        sys.exit(
            f"Desktop sharing stopped ({type(exc).__name__}). Reopen Desktop normally."
        )
