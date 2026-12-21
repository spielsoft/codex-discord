"""Opt-in, single-launch Desktop integration. Never edit the app or user profile."""

import argparse
import os
import struct
import subprocess
import sys
from pathlib import Path

import psutil

from .codex import BridgeError
from .discovery import listener
from .shortcut import configure_output
from .windows_runtime import store_runtime as _store_runtime

NATIVE = "CODEX_DISCORD_NATIVE_CLI"
_STORE_ALIAS = Path("Microsoft/WindowsApps/chatgpt-desktop.exe")
_STORE_FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"
_IO_REPARSE_TAG_APPEXECLINK = 0x8000001B


def executable(path):
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise BridgeError("Expected an absolute path to an installed executable.")
    return path.resolve(strict=True)


def _store_alias():
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    return local / _STORE_ALIAS if local.is_absolute() else None


def _alias_data(alias):
    import win32file as fs
    import winerror
    import winioctlcon

    # Open the link itself. Resolving the executable can fail with WinError 1920.
    try:
        handle = fs.CreateFile(
            str(alias),
            0,
            fs.FILE_SHARE_READ | fs.FILE_SHARE_WRITE | fs.FILE_SHARE_DELETE,
            None,
            fs.OPEN_EXISTING,
            fs.FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        try:
            return fs.DeviceIoControl(
                handle, winioctlcon.FSCTL_GET_REPARSE_POINT, None, 16384
            )
        finally:
            handle.Close()
    except fs.error as exc:
        if exc.winerror in (
            winerror.ERROR_FILE_NOT_FOUND,
            winerror.ERROR_PATH_NOT_FOUND,
        ):
            return None
        raise BridgeError("Cannot inspect the chatgpt-desktop.exe alias.") from None


def _registered_package(full_name):
    import ctypes

    path = ctypes.create_unicode_buffer(32768)
    length = ctypes.c_uint32(len(path))
    status = ctypes.windll.kernel32.GetPackagePathByFullName(
        full_name, ctypes.byref(length), path
    )
    return Path(path.value) if status == 0 else None


def _alias_target(alias):
    data = _alias_data(alias)
    if data is None:
        return None
    error = BridgeError(
        "The chatgpt-desktop.exe alias does not identify the installed Codex app."
    )
    try:
        # Version 3 AppExecLink stores the family, AUMID and executable as UTF-16.
        tag, size, version = struct.unpack_from("<IH2xI", data)
        family, app_id, target, *tail = data[12:].decode("utf-16-le").split("\0")
    except (struct.error, ValueError):
        raise error from None
    app = Path(target)
    package = app.parent.parent
    # Package full name: name_version_architecture_resourceId_publisherId.
    fields = package.name.split("_")
    if (
        tag != _IO_REPARSE_TAG_APPEXECLINK
        or size != len(data) - 8
        or version != 3
        or tail not in ([""], ["0", ""])
        or family != _STORE_FAMILY
        or app_id != _STORE_FAMILY + "!App"
        or not app.is_absolute()
        or app != package / "app/ChatGPT.exe"
        or len(fields) != 5
        or f"{fields[0]}_{fields[-1]}" != family
        or _registered_package(package.name) != package
        or not app.is_file()
    ):
        raise error
    return app


def store_paths():
    """Prefer the registered alias, using Appx only for pre-ChatGPT packages."""
    alias = _store_alias()
    if alias:
        app = _alias_target(alias)
        if app is not None:
            return alias, _store_runtime(
                app.parent / "resources/codex.exe",
                Path(os.environ["LOCALAPPDATA"]) / "OpenAI/Codex/bin",
            )
    error = BridgeError(
        "Cannot locate the Codex Store app. Enable the chatgpt-desktop.exe alias "
        "or supply both -App and -Runtime."
    )
    root = Path(os.environ.get("SystemRoot", ""))
    if not root.is_absolute():
        raise error
    powershell = root / "System32/WindowsPowerShell/v1.0/powershell.exe"
    query = (
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
        "Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | "
        f"Where-Object PackageFamilyName -eq '{_STORE_FAMILY}' | "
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
    if not base.is_absolute() or (base / "ChatGPT.exe").is_file():
        raise error
    bundle = base / "resources/codex.exe"
    if (base / "Codex.exe").is_file() and bundle.is_file():
        return executable(base / "Codex.exe"), bundle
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
        elif not app or not cli:
            raise BridgeError(
                "Supply --app and --runtime from the installed desktop app."
            )
        elif app == _store_alias():
            if _alias_target(app) is None:
                raise BridgeError("Enable the chatgpt-desktop.exe app execution alias.")
        else:
            app = executable(app)
    else:
        raise BridgeError("Desktop launch is available on macOS and Windows.")
    native, adapter = executable(cli), executable(entry)
    if native in (app, adapter) or native.name.lower() not in ("codex", "codex.exe"):
        raise BridgeError("Choose the desktop app's own Codex executable.")
    return app, {"CODEX_CLI_PATH": str(adapter), NATIVE: str(native)}


def _store_process(pid):
    import ctypes

    import win32api
    import win32con
    import winerror

    # A still-running instance may belong to the previous Store version.
    try:
        handle = win32api.OpenProcess(
            win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
    except win32api.error as exc:
        if exc.winerror in (
            winerror.ERROR_INVALID_PARAMETER,
            winerror.ERROR_ACCESS_DENIED,
        ):
            return False
        raise ctypes.WinError(exc.winerror) from None
    try:
        family = ctypes.create_unicode_buffer(256)
        length = ctypes.c_uint32(len(family))
        status = ctypes.windll.kernel32.GetPackageFamilyName(
            ctypes.c_void_p(int(handle)), ctypes.byref(length), family
        )
    finally:
        handle.Close()
    if status == winerror.APPMODEL_ERROR_NO_PACKAGE:
        return False
    if status:
        raise ctypes.WinError(status)
    return family.value == _STORE_FAMILY


def running_pid(app):
    """Only a Desktop instance owned by the launcher's account blocks startup."""
    mac = sys.platform == "darwin"
    name = "chatgpt" if mac else app.name.casefold()
    alias = not mac and app == _store_alias()
    if alias:
        name = "chatgpt.exe"
    owner = os.getuid() if mac else psutil.Process().username().casefold()
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").casefold() != name:
            continue
        try:
            user = process.uids().real if mac else process.username().casefold()
            if user != owner:
                continue
            if alias:
                if not _store_process(process.pid):
                    continue
            elif not mac and Path(process.exe()) != app:
                continue
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            # Another login may be inaccessible, or the app may just have quit.
            continue
        if not mac and name in ("chatgpt.exe", "codex.exe"):
            # Electron uses the Desktop executable for its subprocesses too.
            # The main process can own the instance even with no window open.
            try:
                if any(arg.startswith("--type=") for arg in process.cmdline()[1:]):
                    continue
            except psutil.NoSuchProcess:
                continue
        return process.pid
    return None


class _ShortcutParser(argparse.ArgumentParser):
    def error(self, message):
        # Unknown arguments may contain private values. Only show known flags.
        for option in ("--app", "--runtime"):
            if message.startswith(f"argument {option}:"):
                raise BridgeError(f"The {option} option needs an executable path.")
        raise BridgeError(
            "Invalid shortcut arguments. Use --app and --runtime together or omit both."
        )


def launch(*, shortcut=False):
    configure_output()
    parser = (_ShortcutParser if shortcut else argparse.ArgumentParser)(
        description=__doc__
    )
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
            if sys.platform == "win32":
                raise BridgeError(
                    f"{running} Use Quit in the Desktop app or its system tray menu, "
                    "then retry. Closing the window may leave Desktop running. "
                    "Leave standalone Codex CLI sessions open."
                )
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
        if shortcut:
            raise
        sys.exit(str(exc))


def gui():
    """Windows shortcuts have no console for startup diagnostics."""
    if sys.platform != "win32":
        return launch()
    import ctypes

    try:
        return launch(shortcut=True)
    except BridgeError as exc:
        message = str(exc)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - GUI has no error stream
        if isinstance(exc, SystemExit) and exc.code in (0, None):
            return 0
        message = (
            "Could not start ChatGPT with Discord. Run codex-discord-desktop "
            "--check from the installed bridge folder or rerun the installer."
        )
    # MB_ICONWARNING | MB_SETFOREGROUND
    ctypes.windll.user32.MessageBoxW(None, message, "ChatGPT with Discord", 0x10030)
    return 1


def desktop_args(argv):
    """Only adapt an ordinary stdio server, never CLI tools or another listener."""
    if listener(argv) != "stdio://":
        return None
    args = argv[argv.index("app-server") + 1 :]
    if args and not args[0].startswith("-"):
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
                from .windows_helpers import transient_helper

                if transient_helper(sys.argv):
                    from .relay import windows_job

                    windows_job()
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
