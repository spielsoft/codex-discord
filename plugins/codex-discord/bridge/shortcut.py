"""Install a per-user Desktop shortcut from inside the verified environment."""

import argparse
import os
import plistlib
import shlex
import shutil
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


def windows_shortcut(folder, scripts, options):
    from win32com.client import Dispatch

    target = folder / (NAME + ".lnk")
    shell = Dispatch("WScript.Shell")
    link = shell.CreateShortcut(str(target))
    if target.exists() and link.Description != BUNDLE:
        raise RuntimeError(f"Not replacing an unrelated shortcut: {target}")
    link.TargetPath = str(scripts / "codex-discord-gui.exe")
    link.Arguments = subprocess.list2cmdline(options)
    link.WorkingDirectory = str(Path.home())
    link.Description = BUNDLE
    link.IconLocation = str(ICONS / "launcher.ico") + ",0"
    link.Save()
    return target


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
    elif sys.platform == "win32":
        from win32com.shell import shell, shellcon

        programs = shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, None, 0)
        shortcut = windows_shortcut(Path(programs), scripts, options)
    else:
        sys.exit("Desktop launch is only available on macOS and Windows.")
    print(f"Shortcut: {shortcut}")


if __name__ == "__main__":
    main()
