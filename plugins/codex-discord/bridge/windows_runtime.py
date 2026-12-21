"""Select the Store CLI and its Windows helpers as one verified build."""

import hashlib
import json
import os
import shutil
import stat
import tempfile
from contextlib import suppress
from pathlib import Path

from .codex import BridgeError

FILES = (
    "codex.exe",
    "codex-code-mode-host.exe",
    "codex-command-runner.exe",
    "codex-windows-sandbox-setup.exe",
)


def _stamp(folder):
    # A warm launch can reuse the previous verification on a trusted local disk.
    # Never take executable paths from the verification record.
    sizes = {}
    metadata = {}
    for name in FILES:
        info = (folder / name).lstat()
        if not stat.S_ISREG(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OSError("Unexpected runtime file type")
        sizes[name] = info.st_size
        metadata[name] = [info.st_mtime_ns, info.st_ino, info.st_ctime_ns]
    return {"folder": str(folder), "sizes": sizes, "metadata": metadata}


def _digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _remember(record, stamps):
    # Losing this optimization must not prevent a verified launch.
    with suppress(OSError):
        with tempfile.NamedTemporaryFile(
            "w", dir=record.parent, delete=False, encoding="utf-8"
        ) as tmp:
            json.dump(stamps, tmp)
        try:
            os.replace(tmp.name, record)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _matches(folder, hashes):
    return all(_digest(folder / name) == hashes[name] for name in FILES)


def store_runtime(bundle, cache):
    base = Path.home() / ".codex-discord"
    private = base / "runtimes"
    record = base / "desktop-runtime.json"
    previous = None
    with suppress(OSError, ValueError):
        previous = json.loads(record.read_text(encoding="utf-8"))
    try:
        source = _stamp(bundle.parent)
        candidates = []
        for root in (cache, private):
            for cli in root.glob("*/codex.exe"):
                with suppress(OSError, RuntimeError):
                    if cli.resolve(strict=True) != cli:
                        continue
                    candidate = _stamp(cli.parent)
                    if previous == [source, candidate]:
                        return cli
                    if source["sizes"] == candidate["sizes"]:
                        candidates.append((cli, candidate))
        hashes = {name: _digest(bundle.parent / name) for name in FILES}
        if source != _stamp(bundle.parent):
            raise OSError("Package changed during verification")
    except OSError:
        raise BridgeError(
            "Cannot verify the Store app's Codex runtime and helpers. "
            "Finish any Desktop update and retry."
        ) from None
    for cli, candidate in candidates:
        with suppress(OSError):
            if _matches(cli.parent, hashes) and _stamp(cli.parent) == candidate:
                _remember(record, [source, candidate])
                return cli

    # Cache provisioning may lag behind a Store update. Never overwrite a
    # running build. Concurrent installers may each publish a verified copy.
    try:
        private.mkdir(parents=True, exist_ok=True, mode=0o700)
        if private.resolve(strict=True) != private:
            raise OSError("Redirected runtime directory")
        with tempfile.TemporaryDirectory(dir=private) as tmp:
            stage = Path(tmp) / "build"
            stage.mkdir()
            for name in FILES:
                shutil.copyfile(bundle.parent / name, stage / name)
            if not _matches(stage, hashes):
                raise OSError("Runtime copy verification failed")
            target = private / (hashes[bundle.name] + "-" + Path(tmp).name)
            stage.rename(target)
        _remember(record, [source, _stamp(target)])
        return target / bundle.name
    except (OSError, RuntimeError):
        raise BridgeError(
            "Cannot prepare the private Codex runtime. Check free disk space "
            "or open ChatGPT normally once, quit it and retry."
        ) from None
