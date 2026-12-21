"""Identify Desktop helpers whose lifetime belongs to the invoking wrapper."""

import os


def transient_helper(argv):
    # Only recognize Desktop's startup RPCs and its foreground Work executor.
    # Unknown subcommands may deliberately launch a persistent daemon.
    command = None
    startup = False
    valued = {"-c", "--config", "--enable", "--disable"}
    args = iter(argv[1:])
    for arg in args:
        if arg in valued:
            value = next(args, "")
            if not value or value.startswith("-"):
                return False
        elif command is None:
            if arg == "app-server":
                valued.add("--startup-client-info")
            elif arg == "exec-server":
                valued.update(("--concurrent-requests", "--remote", "--environment-id"))
            else:
                return False
            command = arg
        elif command == "exec-server":
            return False
        elif arg in ("--startup-oauth", "--print-startup-config", "--startup-sign-out"):
            startup = True
        elif arg == "--listen":
            if next(args, None) != "stdio://":
                return False
        elif arg not in (
            "--analytics-default-enabled",
            "--stdio",
            "--listen=stdio://",
        ):
            return False
    return startup or (
        command == "exec-server"
        and os.environ.get("CODEX_EXEC_SERVER_EXIT_ON_STDIN_CLOSE") == "true"
    )
