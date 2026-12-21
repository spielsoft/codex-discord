import subprocess
import sys
import unittest

from bridge.session import SECRET


class SecretFilter(unittest.TestCase):
    def test_coding_examples_do_not_hide_a_later_credential(self):
        for text in (
            "def login(token: str) -> None:",
            "Set max_token = 4096 in the config.",
            "The Authorization: header is parsed in auth.py.",
            "I renamed the password: field label in the form.",
            "Use --api-key VALUE on the command line.",
        ):
            with self.subTest(text=text):
                self.assertNotRegex(text, SECRET)
                self.assertRegex(text + "\npassword=x", SECRET)

    def test_ambiguous_values_still_match(self):
        for text in (
            "token: str",
            "def login(token: str = 'x') -> None:",
            "MAX_TOKEN=4096",
            "max_token=123456789012345678",
            "Use --password VALUE",
            "max_token = 4096.bad",
            "password: field",
            'password: "field label"',
            "Authorization: header",
            "Authorization: Bearer x",
            "Use --api-key value on the command line.",
            "Use --api-key VALUE-123 on the command line.",
            "tool --api-key VALUE",
        ):
            self.assertRegex(text, SECRET)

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
