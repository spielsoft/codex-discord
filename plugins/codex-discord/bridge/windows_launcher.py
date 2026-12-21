"""Stand-alone Windows launcher installed beside runtime.json."""

import json
import re
import subprocess
import sys
from pathlib import Path


def launch():
    base = Path(__file__).absolute().parent
    record = json.loads((base / "runtime.json").read_text(encoding="utf-8"))
    env = Path(record["environment"])
    scripts = env / "Scripts"
    gui = scripts / "codex-discord-gui.exe"
    if (
        env.parent != base
        or not re.fullmatch(r"env-[a-zA-Z0-9_-]+", env.name)
        or Path(record["python"]) != scripts / "python.exe"
        or Path(record["command"]) != scripts / "codex-discord.exe"
        or gui.resolve(strict=True) != base.resolve() / env.name / "Scripts" / gui.name
    ):
        raise ValueError("Invalid private bridge installation.")
    return subprocess.call([str(gui), *sys.argv[1:]])


if __name__ == "__main__":
    try:
        sys.exit(launch())
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            "Cannot start the private bridge. Rerun the Codex Discord installer.",
            "ChatGPT with Discord",
            0x10030,  # MB_SETFOREGROUND | MB_ICONWARNING
        )
        sys.exit(1)
