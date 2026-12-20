import subprocess
import sys
import unittest

from bridge.session import SECRET


class SecretFilter(unittest.TestCase):
    def test_long_runs_do_not_stall_route_manager(self):
        # Bound the test itself: a regression can block the interpreter for minutes.
        program = """
from bridge.session import SECRET
for char in ("a", "-"):
    assert SECRET.search(char * 100_000) is None
"""
        subprocess.run([sys.executable, "-B", "-c", program], check=True, timeout=5)

    def test_secrets_inside_long_runs_still_match(self):
        for text in (
            "a" * 1000 + "." + "b" * 5 + "." + "c" * 24,
            "prefix--my-flag--api_key example",
            "---token example",
        ):
            self.assertRegex(text, SECRET)
