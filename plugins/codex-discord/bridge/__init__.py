"""One bridge per local Codex server, one private channel per conversation."""

from pathlib import Path

INSTALL_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = (
    INSTALL_ROOT.parents[1]
    if INSTALL_ROOT.parent.name == "plugins"
    and (INSTALL_ROOT.parents[1] / ".agents/plugins/marketplace.json").is_file()
    else INSTALL_ROOT
)
