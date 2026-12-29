"""Provision a private, verified bridge. Bootstraps with the standard library only."""

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent
BASE = Path.home() / ".codex-discord"
WINDOWS = sys.platform == "win32"
PACKAGE_SOURCES = {
    "PIP_INDEX_URL",
    "PIP_EXTRA_INDEX_URL",
    "PIP_FIND_LINKS",
    "PIP_NO_INDEX",
    "PIP_CERT",
    "PIP_PROXY",
}


def package_env():
    # Preserve package sources, not interpreter, destination or install options.
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("PIP_", "PYTHON")) or k.upper() in PACKAGE_SOURCES
    }
    clean["PIP_CONFIG_FILE"] = os.devnull
    return clean


def binary(env, name):
    return env / "Scripts" / (name + ".exe") if WINDOWS else env / "bin" / name


def commands(env):
    return {
        "python": str(binary(env, "python")),
        "command": str(binary(env, "codex-discord")),
    }


def revision():
    # Also catch edits to a local marketplace without relying on a version bump.
    digest = hashlib.sha256()
    for file in [
        PLUGIN / "pyproject.toml",
        *sorted((PLUGIN / "bridge").glob("*.py")),
        PLUGIN / "bridge/icons/launcher.icns",
        PLUGIN / "bridge/icons/launcher.ico",
        PLUGIN / "bridge/requirements.txt",
    ]:
        digest.update(file.name.encode())
        digest.update(file.read_bytes())
    return digest.hexdigest()


def verify(env, version, *, diagnose=False):
    python = binary(env, "python")
    clean = package_env()
    # Never use an interpreter that has lost its virtual environment.
    script = """
import sys
from pathlib import Path
if sys.prefix == sys.base_prefix or Path(sys.prefix).resolve() != Path(sys.argv[1]).resolve():
    sys.exit("Expected the bridge's private virtual environment.")
import aiohttp, discord, psutil, websockets
from codex_discord.codex import CLIENT_VERSION
from codex_discord import desktop, relay, shortcut, approval_forms, approval_options, approval_ui
from codex_discord.__main__ import parse
mode = parse(["run", "--project", sys.argv[1], "--thread", "00000000-0000-0000-0000-000000000001",
              "--bot", "1", "--guild", "2", "--channel", "3", "--user", "4", "--all-approvals"])
if not mode.all_approvals or mode.approvals:
    sys.exit("Bridge version mismatch.")
if CLIENT_VERSION != sys.argv[2]:
    sys.exit("Bridge version mismatch.")
for icon in ("launcher.icns", "launcher.ico"):
    if not (shortcut.ICONS / icon).is_file():
        sys.exit(f"Missing launcher icon: {icon}")
if sys.platform == "win32":
    import win32api, win32file, win32job, win32com.client, winioctlcon
    from codex_discord import windows_launcher, windows_helpers
"""
    try:
        subprocess.run(
            [python, "-I", "-B", "-c", script, env, version],
            env=clean,
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        # Only echo known verifier messages, not arbitrary library or pip output.
        reason = (exc.stderr or b"").decode(errors="replace").strip()
        if reason not in (
            "Expected the bridge's private virtual environment.",
            "Bridge version mismatch.",
            "Missing launcher icon: launcher.icns",
            "Missing launcher icon: launcher.ico",
        ):
            reason = (
                "Bridge import check failed. Check the private Python dependencies."
            )
            if WINDOWS:
                reason += " Verify pywin32 is installed for this interpreter."
        raise RuntimeError(reason) from None
    try:
        subprocess.run(
            [python, "-I", "-m", "pip", "check"],
            check=True,
            capture_output=True,
            env=clean,
        )
    except subprocess.CalledProcessError:
        reason = (
            "pip check failed. Check for missing or incompatible bridge dependencies."
        )
        # Fresh failed builds are discarded; only suggest inspecting a retained env.
        if diagnose:
            reason += f" Run -I -m pip check with the private interpreter at {python}."
        raise RuntimeError(reason) from None
    for name in (
        "codex-discord",
        "codex-discord-runtime",
        "codex-discord-desktop",
        "codex-discord-gui",
    ):
        entry = binary(env, name)
        if not entry.is_file() or not os.access(entry, os.X_OK):
            raise RuntimeError(f"Missing bridge executable: {entry}")
    try:
        subprocess.run(
            [binary(env, "codex-discord"), "--help"],
            env=clean,
            check=True,
            cwd=env,
            capture_output=True,
        )
    except subprocess.CalledProcessError:
        raise RuntimeError(
            "The installed codex-discord --help command failed."
        ) from None


def build(env, version):
    try:
        venv.create(env, with_pip=True, symlinks=not WINDOWS)
    except subprocess.CalledProcessError:
        raise RuntimeError(
            "Could not bootstrap pip. Choose Python with working venv and ensurepip."
        ) from None
    # pip may create build metadata beside pyproject.toml. Keep the cache read-only.
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / "source"
        shutil.copytree(
            PLUGIN / "bridge",
            source / "bridge",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.copyfile(PLUGIN / "pyproject.toml", source / "pyproject.toml")
        subprocess.run(
            [
                binary(env, "python"),
                "-I",
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-cache-dir",
                "--no-input",
                "--quiet",
                str(source),
            ],
            cwd=scratch,
            env=package_env(),
            check=True,
        )
    verify(env, version)


def publish(record, info):
    with tempfile.NamedTemporaryFile(
        "w", dir=record.parent, delete=False, encoding="utf-8"
    ) as tmp:
        json.dump(info, tmp, indent=2)
    os.replace(tmp.name, record)


def prepare(base, *, check=False, codex=None):
    if not check:
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and base.exists():
        info = base.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise RuntimeError(
                "The bridge installation directory must be private to your user."
            )
    record = base / "runtime.json"
    version = json.loads(
        (PLUGIN / ".codex-plugin/plugin.json").read_text(encoding="utf-8")
    )["version"]
    fingerprint = revision()
    failure = ""
    try:
        active = json.loads(record.read_text(encoding="utf-8"))
        env = Path(active["environment"])
        if (
            env.parent == base
            and env.name.startswith("env-")
            and not env.is_symlink()
            and active["revision"] == fingerprint
        ):
            expected = {**active, **commands(env)}
            if codex and not check:
                expected["codex"] = str(codex)
            if check and expected != active:
                raise RuntimeError("The recorded bridge commands are inconsistent.")
            verify(env, version, diagnose=check)
            if expected != active:
                publish(record, expected)
            return env
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as exc:
        if isinstance(exc, RuntimeError):
            failure = f" {exc}"
    if check:
        raise RuntimeError(
            f"Bridge missing, outdated or unhealthy.{failure} Run the installer again."
        )
    # venv entry points contain absolute paths. Build at the final location and
    # change the pointer only after verification. Existing processes keep their files.
    env = Path(tempfile.mkdtemp(prefix="env-", dir=base))
    print(f"Creating private environment with {sys.executable}", flush=True)
    try:
        build(env, version)
        info = {
            "version": version,
            "revision": fingerprint,
            "environment": str(env),
            **commands(env),
        }
        if codex:
            info["codex"] = str(codex)
        publish(record, info)
    except BaseException:
        # This directory was just allocated by mkdtemp, never a supplied path.
        shutil.rmtree(env, ignore_errors=True)
        raise
    return env


def install(args):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    if args.no_desktop and (args.app or args.runtime or args.store):
        raise RuntimeError("Choose either --no-desktop or Desktop paths.")
    if args.store and (not WINDOWS or args.app or args.runtime):
        raise RuntimeError(
            "Store discovery requires Windows without Desktop overrides."
        )
    if WINDOWS and bool(args.app) != bool(args.runtime):
        raise RuntimeError("On Windows specify both --app and --runtime.")
    if args.codex and not args.codex.is_absolute():
        raise RuntimeError("Select an absolute CLI path with CODEX_DISCORD_CODEX.")
    env = prepare(BASE, check=args.check, codex=args.codex)
    print(f"Bridge verified: {binary(env, 'codex-discord')}", flush=True)
    if args.check or args.no_desktop:
        return
    if not args.app and sys.platform == "darwin":
        args.app = next(
            (
                p
                for p in (
                    Path("/Applications/ChatGPT.app"),
                    Path.home() / "Applications/ChatGPT.app",
                )
                if p.is_dir()
            ),
            None,
        )
    if not args.app and not args.store:
        print("CLI ready. No supported Desktop found; no shortcut created.")
        return
    options = ["--app", str(args.app)] if args.app else []
    if args.runtime:
        options.extend(["--runtime", str(args.runtime)])
    stage = "Desktop preflight"
    try:
        subprocess.run(
            [binary(env, "codex-discord-desktop"), "--check", *options], check=True
        )
        stage = "shortcut creation"
        subprocess.run(
            [binary(env, "python"), "-I", "-m", "codex_discord.shortcut", *options],
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = (
            f"exit {exc.returncode}"
            if isinstance(exc, subprocess.CalledProcessError)
            else str(exc)
        )
        print(
            f"CLI ready. Desktop shortcut not installed: {stage} failed ({detail}). "
            "Check Desktop paths and permissions, then rerun the installer. "
            "For CLI only use --no-desktop (PowerShell: -NoDesktop).",
            file=sys.stderr,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument(
        "--codex", type=Path, help="CLI selected by the native installer"
    )
    parser.add_argument(
        "--store", action="store_true", help="Discover the Windows Store app at launch"
    )
    parser.add_argument("--no-desktop", action="store_true")
    parser.add_argument(
        "--check", action="store_true", help="Only verify the private environment"
    )
    try:
        install(parser.parse_args())
    except subprocess.CalledProcessError as exc:
        sys.exit(
            f"Bridge dependency installation failed (exit {exc.returncode}). Check pip and package availability."
        )
    except (OSError, RuntimeError) as exc:
        sys.exit(f"Bridge setup failed: {exc}")
