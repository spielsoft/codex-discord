"""Translate a complete, correlated approval request into concrete RPC replies."""

import os
from copy import deepcopy
from pathlib import Path

from .decisions import COMMAND, FILES, LEGACY, PERMISSIONS, Choice

EXEC, PATCH = LEGACY


def _require(condition):
    if not condition:
        raise ValueError("Unsupported or incomplete approval")


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def _target(value, project, socket_path):
    """Resolve explicit local paths only. Reject grants above or inside private state."""
    _require(_text(value) and not value.startswith(("//", "\\\\")))
    path = Path(value)
    relative = not path.is_absolute()
    if relative:
        _require(project and project.is_absolute() and not path.anchor)
        path = project / path
    if os.name == "nt":
        _require(not path.drive.startswith("\\"))
        _require(not any(p.endswith((" ", ".")) or ":" in p for p in path.parts[1:]))
    roots = [Path.home() / name for name in (".codex-discord", ".codex-discord-bridge")]
    if socket_path:
        roots.append(socket_path.parent)
    # A symlink may point either into or out of private storage. Check both
    # names, case-insensitively even on macOS when the leaf doesn't exist.
    for normalize in (os.path.abspath, Path.resolve):
        target = Path(normalize(path))
        if relative:
            _require(target.is_relative_to(normalize(project)))
        target = Path(str(target).casefold())
        for root in roots:
            private = Path(str(normalize(root)).casefold())
            _require(
                not (target.is_relative_to(private) or private.is_relative_to(target))
            )
    return target


def _grants(profile, socket_path):
    """Validate overlays and index each explicit file grant by its wire position."""
    _require(isinstance(profile, dict) and profile.keys() <= {"network", "fileSystem"})
    net = profile.get("network")
    if net is not None:
        _require(isinstance(net, dict) and net.keys() <= {"enabled"})
        _require(net.get("enabled") is None or type(net["enabled"]) is bool)
    fs = profile.get("fileSystem")
    if fs is None:
        return []
    _require(
        isinstance(fs, dict)
        and fs.keys() <= {"entries", "read", "write", "globScanMaxDepth"}
    )
    depth = fs.get("globScanMaxDepth")
    _require(depth is None or (type(depth) is int and depth > 0))
    grants = []
    for key in ("entries", "read", "write"):
        items = fs.get(key)
        if items is None:
            continue
        _require(isinstance(items, list))
        if key != "entries" and fs.get("entries"):
            # Current servers mirror explicit paths in legacy fields. Count
            # them once, and refuse any disagreement between representations.
            _require(items == _paths(fs["entries"], key))
            continue
        for index, value in enumerate(items):
            access = key
            if key == "entries":
                _require(isinstance(value, dict) and value.keys() == {"path", "access"})
                access, value = value["access"], value["path"]
                _require(isinstance(value, dict))
                if access == "deny":
                    # Deny patterns and special paths are retained verbatim, never offered.
                    kind = value.get("type")
                    _require(
                        (kind == "path" and _text(value.get("path")))
                        or (kind == "glob_pattern" and _text(value.get("pattern")))
                        or (
                            kind == "special"
                            and isinstance(value.get("value"), dict)
                            and _text(value["value"].get("kind"))
                        )
                    )
                    continue
                _require(access in ("read", "write") and value.get("type") == "path")
                _require(value.keys() == {"type", "path"})
                value = value["path"]
            grants.append((key, index, access, _target(value, None, socket_path)))
    return grants


def _paths(entries, access):
    return [entry["path"]["path"] for entry in entries if entry["access"] == access]


def _subset(files, entries):
    selected = dict(files, entries=entries)
    for access in ("read", "write"):
        if files.get(access) is not None:
            selected[access] = _paths(entries, access)
    return selected


def _profiles(profile, grants):
    network = (profile.get("network") or {}).get("enabled") is True
    if not network and not grants:
        return
    yield "All requested", profile
    files = profile.get("fileSystem")
    if network and grants:
        yield "Files only", {"fileSystem": files}
        network_only = {"network": profile["network"]}
        denies = [x for x in files.get("entries") or [] if x["access"] == "deny"]
        if denies:
            network_only["fileSystem"] = _subset(files, denies)
        yield "Network only", network_only
    # Keep projection and review size bounded on large profiles.
    if not 2 <= len(grants) <= 64:
        return
    for key, index, access, path in grants:
        # Dropping a nested read-only exception could broaden a write grant.
        if access == "write" and any(
            mode == "read" and other.is_relative_to(path)
            for _, _, mode, other in grants
        ):
            continue
        if key == "entries":
            selected = _subset(
                files,
                [
                    entry
                    for i, entry in enumerate(files[key])
                    if i == index or entry["access"] == "deny"
                ],
            )
        else:
            selected = dict(files)
            for group in ("read", "write"):
                if files.get(group):
                    selected[group] = [files[key][index]] if group == key else []
        partial = {} if network else dict(profile)
        partial["fileSystem"] = selected
        yield f"{key}[{index}] ({access})", partial


def _permissions(params, socket_path):
    denied = Choice("Deny permissions", {"permissions": {}, "scope": "turn"})
    profile = params.get("permissions")
    if not _text(params.get("cwd")) or params.get("environmentId") not in (
        None,
        "local",
    ):
        return [denied]
    try:
        grants = _grants(profile, socket_path)
    except (OSError, RuntimeError, ValueError):
        return [denied]
    choices = []
    for label, subset in _profiles(profile, grants):
        result = {"permissions": subset, "scope": "turn"}
        choices.extend(
            [
                Choice(
                    f"{label} · turn + strict review",
                    dict(result, strictAutoReview=True),
                    True,
                ),
                Choice(f"{label} · turn", result, True),
                Choice(f"{label} · session", dict(result, scope="session"), True),
            ]
        )
    return [*choices, denied]


def _policy(item, params, index):
    """Never construct an amendment from a proposal or operator-provided text."""
    if not isinstance(item, dict) or len(item) != 1:
        return None
    key, body = next(iter(item.items()))
    if not isinstance(body, dict):
        return None
    if key == "acceptWithExecpolicyAmendment" and body.keys() == {
        "execpolicy_amendment"
    }:
        if params.get("command") is None:
            return None
        rule = body["execpolicy_amendment"]
        proposed = params.get("proposedExecpolicyAmendment")
        if not isinstance(rule, list) or not rule or not all(_text(s) for s in rule):
            return None
        if proposed is not None and rule != proposed:
            return None
        label = "Allow + save command rule"
    elif key == "applyNetworkPolicyAmendment" and body.keys() == {
        "network_policy_amendment"
    }:
        rule = body["network_policy_amendment"]
        proposed = params.get("proposedNetworkPolicyAmendments")
        context = params.get("networkApprovalContext")
        if not isinstance(rule, dict) or rule.keys() != {"host", "action"}:
            return None
        if (
            not context
            or rule["host"] != context["host"]
            or rule["action"] not in ("allow", "deny")
        ):
            return None
        if proposed is not None and (
            not isinstance(proposed, list) or rule not in proposed
        ):
            return None
        label = "Save host " + rule["action"] + " rule"
    else:
        return None
    return Choice(f"{label} · availableDecisions[{index}]", {"decision": item}, True)


def _command(params, extended, socket_path):
    kind = params.get("kind", "command")
    command = params.get("command")
    host = params.get("networkApprovalContext")
    extra = params.get("additionalPermissions")
    environment = params.get("environmentId")
    remote = environment not in (None, "local")
    _require(not remote or _text(environment))
    _require(kind in ("command", "humanCommand", "writeStdin"))
    _require(
        extended
        or (kind == "command" and not remote and host is None and extra is None)
    )
    if host is not None:
        _require(isinstance(host, dict) and _text(host.get("host")))
        _require(host.get("protocol") in ("http", "https", "socks5Tcp", "socks5Udp"))
    if extra is not None:
        _grants(extra, socket_path)
        _require(not (remote and extra.get("fileSystem")))
    if kind == "writeStdin":
        _require(_text(params.get("itemId")) and _text(params.get("approvalId")))
        _require(isinstance(command, str) and command != "")
        label = "Send terminal input once"
    elif kind == "command" and host and command is None:
        label = "Allow host once"
    else:
        _require(_text(command) and _text(params.get("cwd")))
        label = "Approve checkpoint once" if kind == "humanCommand" else "Allow once"

    offered = params.get("availableDecisions")
    if offered is None:
        offered = ["accept", "decline", "cancel"]
    _require(isinstance(offered, list))
    if not extended:
        _require("accept" in offered and ("decline" in offered or "cancel" in offered))
    choices = []
    for index, item in enumerate(offered):
        result = {"decision": item}
        if item == "accept":
            choices.append(Choice(label, result, remote or extra is not None))
        elif item in ("decline", "cancel"):
            choices.append(
                Choice("Decline" if item == "decline" else "Cancel turn", result)
            )
        elif extended and kind == "command":
            if item == "acceptForSession":
                choices.append(Choice("Allow for session", result, True))
            elif choice := _policy(item, params, index):
                choices.append(choice)
    return choices


def _patch(params, changes, project, socket_path, legacy):
    if legacy:
        files = params.get("fileChanges")
        _require(isinstance(files, dict) and files)
        changes = [{"path": path, "kind": kind} for path, kind in files.items()]
    _require(isinstance(changes, list) and changes)
    for change in changes:
        _require(isinstance(change, dict))
        _target(change.get("path"), project, socket_path)
        kind = change.get("kind")
        _require(
            isinstance(kind, dict) and kind.get("type") in ("add", "delete", "update")
        )
        update = kind["type"] == "update"
        if update and kind.get("move_path") is not None:
            _target(kind["move_path"], project, socket_path)
        if legacy:
            data = kind.get("unified_diff" if update else "content")
        else:
            data = change.get("diff")
        known = {"type", "move_path"} if update else {"type"}
        if legacy:
            known.add("unified_diff" if update else "content")
        _require(kind.keys() <= known)
        _require(isinstance(data, str) and data)
    if params.get("grantRoot") is not None:
        _target(params["grantRoot"], project, socket_path)


def _files_or_legacy(legacy, root):
    # grantRoot has unstable session semantics. Never promise one-shot access.
    result = [
        Choice(
            "Approve with requested root" if root else "Allow once",
            {"decision": "approved" if legacy else "accept"},
            root,
        ),
        Choice(
            "Allow for session" + (" with root" if root else ""),
            {"decision": "approved_for_session" if legacy else "acceptForSession"},
            True,
        ),
    ]
    denied = {"denied": {"rejection": "Declined by operator"}} if legacy else "decline"
    return [
        *result,
        Choice("Decline", {"decision": denied}),
        Choice("Cancel turn", {"decision": "abort" if legacy else "cancel"}),
    ]


def options(
    method: str,
    params: dict,
    changes: list | None,
    extended: bool,
    *,
    socket_path: Path | None = None,
    project: Path | None = None,
) -> list[Choice]:
    """Return a snapshot. Unsupported or incomplete requests stay local."""
    if not isinstance(params, dict):
        return []
    try:
        if method == COMMAND:
            return deepcopy(_command(params, extended, socket_path))
        if not extended:
            return []
        if method == PERMISSIONS:
            return deepcopy(_permissions(params, socket_path))
        if method in LEGACY:
            _require(
                _text(params.get("conversationId")) and _text(params.get("callId"))
            )
        if method == EXEC:
            args = params.get("command")
            _require(isinstance(args, list) and args and _text(args[0]))
            _require(all(isinstance(arg, str) and "\0" not in arg for arg in args))
            _require(_text(params.get("cwd")))
        elif method in (FILES, PATCH):
            _patch(params, changes, project, socket_path, method == PATCH)
        else:
            return []
        choices = _files_or_legacy(
            method in LEGACY, params.get("grantRoot") is not None
        )
        offered = params.get("availableDecisions")
        if offered is None:
            return choices
        _require(isinstance(offered, list))
        return [c for c in choices if c.result["decision"] in offered]
    except (OSError, RuntimeError, ValueError):
        return []
