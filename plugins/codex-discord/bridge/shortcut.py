"""Install a per-user Desktop shortcut from inside the verified environment."""

import argparse
import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

NAME = "ChatGPT with Discord"
BUNDLE = "com.spielsoft.codex-discord.launcher"
ICONS = Path(__file__).with_name("icons")


def mac_shortcut(folder, scripts, options):
    app = folder / (NAME + ".app")
    contents = app / "Contents"
    info = contents / "Info.plist"
    target = contents / "MacOS" / "launch"
    icon = contents / "Resources" / "launcher.icns"
    if app.exists():
        metadata = plistlib.loads(info.read_bytes()) if info.is_file() else {}
        if metadata.get("CFBundleIdentifier") != BUNDLE:
            raise RuntimeError(f"Not replacing an unrelated application: {app}")
    else:
        metadata = {
            "CFBundleIdentifier": BUNDLE,
            "CFBundleExecutable": target.name,
            "CFBundleName": NAME,
            "CFBundlePackageType": "APPL",
            "LSUIElement": True,
        }
    target.parent.mkdir(parents=True, exist_ok=True)
    icon.parent.mkdir(exist_ok=True)
    shutil.copyfile(ICONS / icon.name, icon)
    metadata["CFBundleIconFile"] = icon.name
    info.write_bytes(plistlib.dumps(metadata))
    command = shlex.join([str(scripts / "codex-discord-desktop"), *options])
    with tempfile.NamedTemporaryFile(
        "w", dir=target.parent, delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(f"""#!/bin/sh
cd "$HOME" || exit 1
if ! detail=$({command} 2>&1); then
    /usr/bin/osascript - "$detail" <<'APPLESCRIPT'
on run argv
    display dialog (item 1 of argv) with title "{NAME}" buttons {{"OK"}} default button 1 with icon caution
end run
APPLESCRIPT
    exit 1
fi
""")
    os.chmod(tmp.name, 0o755)
    os.replace(tmp.name, target)
    os.utime(app, None)  # Let Finder notice a refreshed icon on reinstall.
    return app


def windows_launcher(base):
    # The verified environment can change even on a CLI-only repair. Keep
    # both files outside env-* so existing shortcuts follow runtime.json.
    pythonw = Path(sys._base_executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise RuntimeError("Windows shortcuts require a Python with pythonw.exe.")
    launcher = Path(__file__).with_name("windows_launcher.py")
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        for source in (launcher, ICONS / "launcher.ico"):
            staged = Path(tmp) / source.name
            shutil.copyfile(source, staged)
            os.replace(staged, base / source.name)
    return pythonw, subprocess.list2cmdline(
        ["-I", "-S", "-B", str(base / launcher.name)]
    )


def windows_shortcut(
    folder, base, launcher, options, *, location="Start menu", menu_args=None
):
    from win32com.client import Dispatch
    from win32com.shell import shell, shellcon

    target = folder / (NAME + ".lnk")
    try:
        info = target.lstat()
    except FileNotFoundError:
        if location == "Taskbar":
            return None, None
        info = None
    if info and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError(f"Not following a redirected shortcut: {target}")
    link = Dispatch("WScript.Shell").CreateShortcut(str(target))
    pythonw, prefix = launcher
    old_args = None
    if info:
        old = Path(link.TargetPath)
        old_args = link.Arguments
        if old.name.lower() == "pythonw.exe" and (
            old_args == prefix or old_args.startswith(prefix + " ")
        ):
            old_args = old_args[len(prefix) :].lstrip()
        elif old.parent.parent.parent != base or not old.match(
            "env-*/Scripts/codex-discord-gui.exe"
        ):
            raise RuntimeError(f"Not replacing an unrelated shortcut: {target}")
        if link.Description != BUNDLE:
            raise RuntimeError(f"Not replacing an unrelated shortcut: {target}")
    else:
        link.WorkingDirectory = str(Path.home())
        link.Description = BUNDLE
    link.TargetPath = str(pythonw)
    # Update copies of the previous menu shortcut, but keep custom arguments.
    args = old_args
    if location == "Start menu" or old_args is None or old_args == menu_args:
        args = subprocess.list2cmdline(options)
    link.Arguments = prefix + (" " + args if args else "")
    link.IconLocation = str(base / "launcher.ico") + ",0"
    link.Save()
    if location == "Taskbar":
        shell.SHChangeNotify(
            shellcon.SHCNE_UPDATEITEM, shellcon.SHCNF_PATHW, str(target), None
        )
    return target, old_args


def configure_output():
    # Windows GUI processes can lack streams; pipes may use a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")


def main():
    configure_output()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=sys.platform != "win32")
    parser.add_argument("--runtime")
    args = parser.parse_args()
    # No paths on a Store shortcut: launch resolves the current package.
    options = ["--app", args.app] if args.app else []
    if args.runtime:
        options.extend(["--runtime", args.runtime])
    scripts = Path(sys.executable).parent
    if sys.platform == "darwin":
        shortcut = mac_shortcut(Path.home() / "Applications", scripts, options)
        print(f"Shortcut: {shortcut}")
    elif sys.platform == "win32":
        from pywintypes import com_error
        from win32com.shell import shell, shellcon

        base = scripts.parent.parent
        if not scripts.match("env-*/Scripts") or not (base / "runtime.json").is_file():
            sys.exit("Install shortcuts from the private bridge environment.")
        try:
            launcher = windows_launcher(base)
        except (OSError, RuntimeError) as exc:
            sys.exit(f"Could not install Windows launcher: {exc}")
        menu_args = None
        for location, kind in (
            ("Start menu", shellcon.CSIDL_PROGRAMS),
            ("Desktop", shellcon.CSIDL_DESKTOPDIRECTORY),
            ("Taskbar", shellcon.CSIDL_APPDATA),
        ):
            try:
                folder = Path(shell.SHGetFolderPath(0, kind, None, 0))
                if not folder.is_absolute():
                    raise RuntimeError("Windows did not return a shortcut directory.")
                if location == "Taskbar":
                    folder /= (
                        "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
                    )
                shortcut, old_args = windows_shortcut(
                    folder,
                    base,
                    launcher,
                    options,
                    location=location,
                    menu_args=menu_args,
                )
                if location == "Start menu":
                    menu_args = old_args
                if shortcut:
                    print(f"Shortcut: {shortcut}")
            except (OSError, RuntimeError, com_error) as exc:
                if location == "Start menu":
                    sys.exit(f"Could not install Start menu shortcut: {exc}")
                print(f"Skipped {location} shortcut: {exc}", file=sys.stderr)
    else:
        sys.exit("Desktop launch is only available on macOS and Windows.")


if __name__ == "__main__":
    main()
