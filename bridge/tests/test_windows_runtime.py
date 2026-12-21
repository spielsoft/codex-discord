"""Store runtime selection, bootstrap and diagnostics with disposable files."""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge.codex import BridgeError

from bridge import REPO_ROOT, desktop
from bridge import windows_runtime as runtime


class StoreRuntime(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.base = self.home / ".codex-discord"
        self.base.mkdir()
        self.cache = self.home / "OpenAI/Codex/bin"
        self.bundle = self.home / "Store 1/resources/codex.exe"
        self.bundle.parent.mkdir(parents=True)
        for name in runtime.FILES:
            (self.bundle.parent / name).write_text(name)

    def select(self):
        return runtime.store_runtime(self.bundle, self.cache)

    def test_warm_start_reuses_verification_until_package_or_helper_changes(self):
        cached = self.cache / "build"
        shutil.copytree(self.bundle.parent, cached)
        self.assertEqual(self.select(), cached / "codex.exe")
        with patch.object(runtime, "_digest", side_effect=AssertionError("rehashed")):
            self.assertEqual(self.select(), cached / "codex.exe")
        helper = runtime.FILES[1]
        (cached / helper).write_text("x" * len(helper))
        os.utime(cached / helper, (1234567890, 1234567890))
        private = self.select()
        self.assertTrue(private.is_relative_to(self.base / "runtimes"))
        self.assertEqual((private.parent / helper).read_text(), helper)
        self.assertEqual(self.select(), private)
        old = self.bundle
        self.bundle = self.home / "Store 2/resources/codex.exe"
        shutil.copytree(old.parent, self.bundle.parent)
        self.bundle.write_text("new build")
        self.assertNotEqual(self.select(), private)
        self.assertEqual(private.read_text(), "codex.exe")

    def test_missing_cache_and_damaged_receipt(self):
        cli = self.select()
        self.assertEqual({p.name for p in cli.parent.iterdir()}, set(runtime.FILES))
        record = self.base / "desktop-runtime.json"
        for data in ("{", json.dumps({"exe": "foreign.exe"})):
            record.write_text(data)
            self.assertEqual(self.select(), cli)
        (cli.parent / runtime.FILES[-1]).unlink()
        self.assertNotEqual(self.select(), cli)

    def test_unverified_files_never_published(self):
        with (
            patch.object(shutil, "copyfile", side_effect=lambda _, dst: dst.touch()),
            self.assertRaisesRegex(BridgeError, "private Codex runtime"),
        ):
            self.select()
        self.assertEqual(list((self.base / "runtimes").iterdir()), [])
        self.assertFalse((self.base / "desktop-runtime.json").exists())
        (self.bundle.parent / runtime.FILES[-1]).unlink()
        with self.assertRaisesRegex(BridgeError, "helpers"):
            self.select()

    @unittest.skipUnless(os.name == "nt", "Windows installer")
    def test_powershell_bootstrap_with_no_cli_or_cache(self):
        # Extract the actual bootstrap function without running marketplace setup.
        script = """
$ErrorActionPreference = 'Stop'
$ast = [scriptblock]::Create((Get-Content -LiteralPath $env:TEST_INSTALLER -Raw)).Ast
$function = $ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Find-StoreRuntime'}, $true)
. ([scriptblock]::Create($function.Extent.Text))
Find-StoreRuntime $env:TEST_BUNDLE
"""

        def bootstrap():
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=self.home,
                check=False,
                env=dict(
                    os.environ,
                    USERPROFILE=str(self.home),
                    LOCALAPPDATA=str(self.home),
                    TEST_INSTALLER=str(REPO_ROOT / "install.ps1"),
                    PSModuleAnalysisCachePath=str(self.home / "ModuleAnalysisCache"),
                    TEST_BUNDLE=str(self.bundle),
                ),
                capture_output=True,
                text=True,
                timeout=25,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return Path(result.stdout.strip())

        cli = bootstrap()
        self.assertEqual(bootstrap(), cli)
        self.assertEqual(self.select(), cli)
        cached = self.cache / "build"
        shutil.copytree(self.bundle.parent, cached)
        self.assertEqual(bootstrap(), cached / "codex.exe")
        (cached / runtime.FILES[2]).write_text("wrong")
        self.assertEqual(bootstrap(), cli)


@unittest.skipUnless(os.name == "nt", "Windows GUI")
class Gui(unittest.TestCase):
    def test_usage_error_and_unexpected_failure_are_safe_and_visible(self):
        for args, expected in (
            (["--runtime"], "--runtime"),
            (["--unknown", "PRIVATE"], "Invalid shortcut"),
            ([], "rerun the installer"),
        ):
            with (
                self.subTest(args=args),
                patch.object(sys, "argv", ["gui", *args]),
                patch.object(sys, "stderr", None),
                patch.object(desktop, "settings", side_effect=ValueError("PRIVATE")),
                patch.object(ctypes.windll.user32, "MessageBoxW") as box,
            ):
                self.assertEqual(desktop.gui(), 1)
                _, text, _, flags = box.call_args.args
                self.assertIn(expected, text)
                self.assertNotIn("PRIVATE", text)
                self.assertTrue(flags & 0x10000)
