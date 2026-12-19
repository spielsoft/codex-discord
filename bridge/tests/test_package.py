"""Exercise only the files copied into the Codex plugin cache."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bridge import REPO_ROOT


class Package(unittest.TestCase):
    def test_marketplace_and_plugin_contract(self):
        listing = json.loads(
            (REPO_ROOT / ".agents/plugins/marketplace.json").read_text()
        )
        (entry,) = listing["plugins"]
        root = REPO_ROOT / entry["source"]["path"]
        manifest = json.loads((root / ".codex-plugin/plugin.json").read_text())
        self.assertEqual(entry["name"], manifest["name"])
        self.assertEqual(manifest["version"].split("+")[0], "0.6.0")
        self.assertNotIn("mcpServers", manifest)
        self.assertFalse((root / ".mcp.json").exists())
        self.assertFalse((root / "hooks/hooks.json").exists())
        skills = sorted((root / manifest["skills"]).glob("*/SKILL.md"))
        self.assertEqual(skills, [root / "skills/discord/SKILL.md"])

    def test_bridge_runs_from_standalone_plugin(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "plugin copy"
            shutil.copytree(
                REPO_ROOT / "plugins" / "codex-discord",
                package,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            self.assertTrue((package / "bridge/requirements.txt").is_file())
            self.assertTrue((package / "skills/discord/references/bridge.md").is_file())
            env = os.environ.copy()
            env.pop("PYTHONPATH", None)
            for command in ("probe", "serve", "local", "run"):
                with self.subTest(command=command):
                    result = subprocess.run(
                        [sys.executable, "-B", "-m", "bridge", command, "--help"],
                        check=False,
                        cwd=package,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
