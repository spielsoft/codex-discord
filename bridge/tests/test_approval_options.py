"""Synthetic app-server requests. No server, credentials or Discord client involved."""

import unittest
from pathlib import Path
from unittest.mock import patch

from bridge.approval_options import options
from bridge.decisions import COMMAND, FILES, LEGACY, PERMISSIONS

PROJECT = Path.cwd() / "synthetic-project"
HOME = Path.cwd() / "synthetic-home"
PRIVATE = HOME / ".codex-discord-bridge"
SOCKET = PROJECT.parent / "synthetic-socket" / "rpc"
EXEC, PATCH = LEGACY
CALL = {"conversationId": "thread", "callId": "call"}
DEFAULT = ["accept", "decline", "cancel"]


def command(**params):
    return {"cwd": str(PROJECT), "command": "echo 1", **params}


def entry(access, path):
    return {"access": access, "path": {"type": "path", "path": str(path)}}


def decisions(choices):
    return [c.result["decision"] for c in choices]


class TestApprovalOptions(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(Path, "home", return_value=HOME))

    def test_existing_opt_in_does_not_expand_scope(self):
        plain = command(command="echo " + "x" * 3000 + "\n" + chr(96))
        self.assertEqual(decisions(options(COMMAND, plain, None, False)), DEFAULT)
        offered = ["decline", "acceptForSession", "accept", "cancel"]
        params = command(availableDecisions=offered)
        self.assertEqual(
            decisions(options(COMMAND, params, None, False)),
            ["decline", "accept", "cancel"],
        )
        for extra in (
            {"kind": "humanCommand"},
            {"kind": "writeStdin", "itemId": "i", "approvalId": "a"},
            {"environmentId": "remote"},
            {"networkApprovalContext": {"host": "example.org", "protocol": "https"}},
            {"additionalPermissions": {"network": {"enabled": True}}},
            {"availableDecisions": ["acceptForSession", "cancel"]},
        ):
            with self.subTest(extra=extra):
                self.assertFalse(options(COMMAND, command(**extra), None, False))
        self.assertFalse(
            options(EXEC, {**CALL, **command(command=["ls"])}, None, False)
        )
        self.assertFalse(options(PERMISSIONS, {}, None, False))

    def test_checkpoint_and_terminal_input_never_reuse_approvals(self):
        offered = ["acceptForSession", *DEFAULT]
        for kind, data in (("humanCommand", "echo 1"), ("writeStdin", "\n")):
            params = command(
                kind=kind,
                command=data,
                itemId="terminal",
                approvalId="unique",
                availableDecisions=offered,
            )
            choices = options(COMMAND, params, None, True)
            self.assertEqual(decisions(choices), DEFAULT)
            self.assertIn(
                "terminal" if kind == "writeStdin" else "checkpoint", choices[0].label
            )
        for missing in ("itemId", "approvalId", "command"):
            self.assertFalse(
                options(COMMAND, dict(params, **{missing: None}), None, True)
            )

    def test_only_exact_offered_execpolicy_object(self):
        rule = ["git", "status"]
        proposal = {
            "acceptWithExecpolicyAmendment": {"execpolicy_amendment": list(rule)}
        }
        params = command(proposedExecpolicyAmendment=list(rule))
        self.assertEqual(decisions(options(COMMAND, params, None, True)), DEFAULT)
        params["availableDecisions"] = [
            "acceptForSession",
            proposal,
            {"futureDecision": {}},
            {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": ["git"]}},
            {**proposal, "other": "ignored"},
            "decline",
        ]
        choices = options(COMMAND, params, None, True)
        self.assertEqual(decisions(choices), ["acceptForSession", proposal, "decline"])
        self.assertEqual([c.confirm for c in choices], [True, True, False])
        proposal["acceptWithExecpolicyAmendment"]["execpolicy_amendment"].clear()
        self.assertEqual(
            decisions(choices)[1]["acceptWithExecpolicyAmendment"][
                "execpolicy_amendment"
            ],
            rule,
        )

    def test_managed_network_only_persists_rules_for_this_host(self):
        def decision(host, action):
            return {
                "applyNetworkPolicyAmendment": {
                    "network_policy_amendment": {"host": host, "action": action}
                }
            }

        host = "example.org"
        valid = [decision(host, action) for action in ("allow", "deny")]
        params = {
            "networkApprovalContext": {"host": host, "protocol": "socks5Tcp"},
            "availableDecisions": [
                "accept",
                *valid,
                decision("*", "allow"),
                decision(host, "future"),
                "cancel",
            ],
        }
        choices = options(COMMAND, params, None, True)
        self.assertEqual(decisions(choices), ["accept", *valid, "cancel"])
        self.assertTrue(all(choice.confirm for choice in choices[1:3]))
        params["networkApprovalContext"]["protocol"] = "future"
        self.assertFalse(options(COMMAND, params, None, True))

    def test_additional_permissions_and_remote_commands_require_confirmation(self):
        for params in (
            command(additionalPermissions={"network": {"enabled": True}}),
            command(environmentId="remote"),
        ):
            choices = options(COMMAND, params, None, True)
            self.assertEqual(decisions(choices), DEFAULT)
            self.assertTrue(choices[0].confirm)
        for invalid in (
            {"network": True},
            {"fileSystem": {"write": [str(HOME)]}},
            {"future": True},
        ):
            self.assertFalse(
                options(COMMAND, command(additionalPermissions=invalid), None, True)
            )

    def test_file_review_requires_complete_changes_and_safe_paths(self):
        change = {
            "path": "demo",
            "diff": "@@ -1 +1 @@\n-a\n+b",
            "kind": {"type": "update"},
        }
        self.assertFalse(options(FILES, {}, [change], True))
        for bad in (
            None,
            [],
            [change, {}],
            [dict(change, diff="")],
            [dict(change, kind={"type": "update", "move_path": str(PRIVATE)})],
            [dict(change, path=str(SOCKET.parent))],
        ):
            self.assertFalse(
                options(FILES, {}, bad, True, project=PROJECT, socket_path=SOCKET)
            )
        self.assertFalse(
            options(FILES, {"grantRoot": str(HOME)}, [change], True, project=PROJECT)
        )
        choices = options(FILES, {}, [change], True, project=PROJECT)
        self.assertEqual(
            decisions(choices), ["accept", "acceptForSession", "decline", "cancel"]
        )
        self.assertEqual([x.confirm for x in choices], [False, True, False, False])
        root = options(
            FILES, {"grantRoot": str(PROJECT)}, [change], True, project=PROJECT
        )
        self.assertTrue(root[0].confirm)
        self.assertIn("root", root[0].label)

    def test_legacy_requests_use_their_own_response_type(self):
        params = {**CALL, **command(command=["printf", "a b", ""]), "parsedCmd": []}
        patch_params = {
            **CALL,
            "fileChanges": {"demo": {"type": "add", "content": "a"}},
        }
        for method, data in ((EXEC, params), (PATCH, patch_params)):
            choices = options(method, data, None, True, project=PROJECT)
            self.assertEqual(
                decisions(choices),
                [
                    "approved",
                    "approved_for_session",
                    {"denied": {"rejection": "Declined by operator"}},
                    "abort",
                ],
            )
            self.assertTrue(choices[1].confirm)
            self.assertFalse(
                options(method, dict(data, callId=""), None, True, project=PROJECT)
            )
        self.assertFalse(options(EXEC, dict(params, command="printf a b"), None, True))
        patch_params["fileChanges"]["demo"] = {
            "type": "update",
            "unified_diff": "-a\n+b",
            "move_path": str(PRIVATE),
        }
        self.assertFalse(options(PATCH, patch_params, None, True, project=PROJECT))

    def permissions(self, profile):
        return options(
            PERMISSIONS,
            {"permissions": profile, "cwd": str(PROJECT)},
            None,
            True,
            socket_path=SOCKET,
        )

    def test_partial_grants_preserve_deny_entries_and_review_controls(self):
        first = entry("read", PROJECT / "source")
        second = entry("write", PROJECT / "output")
        deny = {
            "access": "deny",
            "path": {"type": "glob_pattern", "pattern": "**/private"},
        }
        fs = {"entries": [first, deny, second], "globScanMaxDepth": 5}
        profile = {"fileSystem": fs, "network": {"enabled": True}}
        choices = self.permissions(profile)
        self.assertEqual(choices[-1].result, {"permissions": {}, "scope": "turn"})
        self.assertFalse(choices[-1].confirm)
        grants = [
            profile,
            {"fileSystem": fs},
            {"network": {"enabled": True}, "fileSystem": dict(fs, entries=[deny])},
            {"fileSystem": dict(fs, entries=[first, deny])},
            {"fileSystem": dict(fs, entries=[deny, second])},
        ]
        self.assertEqual(len(choices), len(grants) * 3 + 1)
        for index, grant in enumerate(grants):
            group = choices[index * 3 : index * 3 + 3]
            self.assertTrue(all(c.confirm and len(c.label) <= 80 for c in group))
            self.assertEqual(
                [c.result for c in group],
                [
                    {"permissions": grant, "scope": "turn", "strictAutoReview": True},
                    {"permissions": grant, "scope": "turn"},
                    {"permissions": grant, "scope": "session"},
                ],
            )

    def test_mirrored_paths_follow_every_subset(self):
        first = entry("read", PROJECT / "in")
        second = entry("write", PROJECT / "out")
        denied = entry("deny", PROJECT / "hidden")
        fs = {
            "entries": [first, denied, second],
            "read": [str(PROJECT / "in")],
            "write": [str(PROJECT / "out")],
        }
        profile = {"fileSystem": fs, "network": {"enabled": True}}
        choices = self.permissions(profile)
        self.assertEqual(len(choices), 16)
        for c in choices[:-1]:
            selected = c.result["permissions"]["fileSystem"]
            self.assertIn(denied, selected["entries"])
            for access in ("read", "write"):
                self.assertEqual(
                    selected[access],
                    [
                        e["path"]["path"]
                        for e in selected["entries"]
                        if e["access"] == access
                    ],
                )
        fs["read"] = [str(PROJECT / "other")]
        self.assertEqual(
            [c.result["permissions"] for c in self.permissions(profile)], [{}]
        )

    def test_no_partial_write_without_read_only_exception(self):
        fs = {"write": [str(PROJECT)], "read": [str(PROJECT / "input")]}
        profile = {"fileSystem": fs, "network": {"enabled": False}}
        choices = self.permissions(profile)
        self.assertTrue(any("read[0]" in c.label for c in choices))
        self.assertFalse(any("write[0]" in c.label for c in choices))
        for c in choices[:-1]:
            self.assertEqual(c.result["permissions"]["network"], {"enabled": False})
            self.assertEqual(c.result["permissions"]["fileSystem"]["read"], fs["read"])

    def test_symlink_in_either_direction_does_not_bypass_private_paths(self):
        for link, target in ((PROJECT / "link", PRIVATE), (PRIVATE / "link", PROJECT)):

            def resolve(path, source=link, destination=target):
                return destination if path == source else path

            with patch.object(Path, "resolve", resolve):
                choices = self.permissions({"fileSystem": {"write": [str(link)]}})
                self.assertEqual([c.result["permissions"] for c in choices], [{}])

    def test_file_decisions_never_exceed_an_explicit_subset(self):
        changes = [{"path": "demo", "kind": {"type": "add"}, "diff": "+one"}]
        params = {"availableDecisions": ["accept", "decline"]}
        choices = options(FILES, params, changes, True, project=PROJECT)
        self.assertEqual(decisions(choices), ["accept", "decline"])

    def test_unknown_or_private_profiles_can_only_be_denied(self):
        for profile in (
            {"network": {"enabled": 1}},
            {
                "fileSystem": {
                    "entries": [
                        {
                            "access": "write",
                            "path": {"type": "special", "value": {"kind": "root"}},
                        }
                    ]
                }
            },
            {
                "fileSystem": {
                    "entries": [
                        {
                            "access": "read",
                            "path": {"type": "glob_pattern", "pattern": "*"},
                        }
                    ]
                }
            },
            {"fileSystem": {"entries": [entry("write", PRIVATE / "example")]}},
            {"fileSystem": {"read": [str(SOCKET.parent)]}},
            {"fileSystem": {"write": [str(HOME)]}},
            {"fileSystem": {"read": [str(HOME / ".CODEX-DISCORD")]}},
            {"fileSystem": {"write": ["relative"]}},
        ):
            with self.subTest(profile=profile):
                self.assertEqual(
                    [c.result for c in self.permissions(profile)],
                    [{"permissions": {}, "scope": "turn"}],
                )
