"""Exercise only the files copied into the Codex plugin cache."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from uuid import uuid4

from bridge.__main__ import parse
from bridge.codex import CLIENT_VERSION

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
        for key in ("composerIcon", "logo"):
            icon = root / manifest["interface"][key]
            self.assertTrue(icon.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        launcher = tomllib.loads((root / "pyproject.toml").read_text())
        self.assertEqual(manifest["version"].split("+")[0], CLIENT_VERSION)
        self.assertEqual(launcher["project"]["version"], CLIENT_VERSION)
        self.assertNotIn("mcpServers", manifest)
        self.assertFalse((root / ".mcp.json").exists())
        self.assertFalse((root / "hooks/hooks.json").exists())
        skills = sorted((root / manifest["skills"]).glob("*/SKILL.md"))
        self.assertEqual(skills, [root / "skills/discord/SKILL.md"])

    def test_pairing_guide_commands_match_bridge(self):
        root = REPO_ROOT / "plugins/codex-discord"
        guide = (root / "skills/discord/references/bridge.md").read_text(
            encoding="utf-8"
        )
        examples = re.findall(r"BRIDGE ([^\n`]+)", guide)
        values = {
            "PROJECT_PATH": str(root),
            "THREAD_UUID": str(uuid4()),
            "BOT_ID": "1",
            "SERVER_ID": "2",
            "CHANNEL_ID": "3",
            "OWNER_ID": "4",
        }
        commands = set()
        for example in examples:
            if example in ("--help", "check"):
                continue  # Discovery depends on the host's current conversation.
            with self.subTest(example=example):
                words = shlex.split(example.replace("ENDPOINT", "--port 51234"))
                args = parse([values.get(word, word) for word in words])
                commands.add(args.command)
                if args.command in {"probe", "run", "status", "stop"}:
                    self.assertEqual(args.port, 51234)
        self.assertEqual(
            commands, {"check", "probe", "serve", "local", "run", "status", "stop"}
        )

    def test_bridge_runs_from_standalone_plugin(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "plugin copy"
            shutil.copytree(
                REPO_ROOT / "plugins" / "codex-discord",
                package,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            self.assertTrue((package / "bridge/requirements.txt").is_file())
            self.assertTrue((package / "setup_bridge.py").is_file())
            self.assertTrue((package / "skills/discord/references/bridge.md").is_file())
            env = os.environ.copy()
            env.pop("PYTHONPATH", None)
            for command in (
                "probe",
                "serve",
                "local",
                "check",
                "run",
                "status",
                "stop",
            ):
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
                    if command == "run":
                        self.assertIn("--all-approvals", result.stdout)
