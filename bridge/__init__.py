"""Use the packaged implementation for repository commands and tests."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
__path__.append(str(REPO_ROOT / "plugins" / "codex-discord" / "bridge"))
