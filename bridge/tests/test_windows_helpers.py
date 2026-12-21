"""Windows Desktop subprocess ownership, without launching the application."""

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import psutil
from bridge.windows_helpers import transient_helper


class Helpers(unittest.TestCase):
    def test_startup_rpcs(self):
        args = ["wrapper", "-c", "x=true", "app-server", "--analytics-default-enabled"]
        for mode in ("--startup-oauth", "--print-startup-config", "--startup-sign-out"):
            self.assertTrue(
                transient_helper([*args, mode, "--startup-client-info", "{}"])
            )

    def test_exec_server_requires_desktop_lifetime_marker(self):
        args = [
            "wrapper",
            "--enable",
            "respect_system_proxy",
            "-c",
            "x=true",
            "exec-server",
            "--concurrent-requests",
            "2",
            "--remote",
            "fixture",
            "--environment-id",
            "local",
        ]
        with patch.dict(os.environ, CODEX_EXEC_SERVER_EXIT_ON_STDIN_CLOSE="true"):
            self.assertTrue(transient_helper(args))
            self.assertFalse(transient_helper([*args, "--listen", "stdio://"]))
            self.assertFalse(transient_helper([*args, "daemon"]))
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(transient_helper(args))

    def test_do_not_claim_other_processes(self):
        for args in (
            ["app-server", "--stdio"],
            ["app-server", "daemon", "start", "--startup-oauth"],
            ["app-server", "--print-startup-config", "proxy"],
            ["app-server", "--startup-oauth", "--listen", "unix://"],
            ["app-server", "--listen=off", "--startup-sign-out"],
            ["app-server", "--startup-oauth", "-c", "--listen=off"],
            ["app-server", "-c", "--startup-oauth"],
            ["exec", "app-server", "--startup-oauth"],
            ["app-server", "--unknown", "--startup-oauth"],
        ):
            with self.subTest(args=args):
                self.assertFalse(transient_helper(["wrapper", *args]))


@unittest.skipUnless(sys.platform == "win32", "Windows helper lifetime")
class HelperLifetime(unittest.IsolatedAsyncioTestCase):
    async def test_forced_runtime_exit_stops_startup_helper(self):
        # Python treats the subcommand as a script in the disposable directory.
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "app-server").write_text(
            "import os, time; print(os.getpid(), flush=True); time.sleep(30)"
        )
        wrapper = """
import os, sys
from bridge import desktop
os.chdir(sys.argv.pop(1))
os.environ[desktop.NATIVE] = sys.executable
sys.exit(desktop.runtime())
"""
        adapter = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-c",
            wrapper,
            folder,
            "app-server",
            "--startup-oauth",
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            pid = await asyncio.wait_for(adapter.stdout.readline(), 10)
            child = psutil.Process(int(pid))
            self.assertEqual(child.ppid(), adapter.pid)
            adapter.kill()
            try:
                await asyncio.to_thread(child.wait, timeout=5)
            except psutil.TimeoutExpired:
                child.kill()
                await asyncio.to_thread(child.wait, timeout=5)
                raise
        finally:
            if adapter.returncode is None:
                adapter.kill()
            await asyncio.wait_for(adapter.wait(), 5)
