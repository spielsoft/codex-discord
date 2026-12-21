# Codex Discord

Pair an existing Codex conversation with a private Discord text channel.
Write in the channel to start a turn or steer the current one. Local user
messages and final replies appear automatically in Discord. Progress updates,
tool output and earlier conversation history stay local.

Only the personal owner of the Discord application can send input. Permission
requests appear in both clients; decisions stay local unless you explicitly
enable one-time Discord buttons for eligible commands.

## Quickstart

Install once per OS account on the computer running Codex. Ask your agent:

> Install https://github.com/SpielSoft/codex-discord using its installer.
> Verify the private environment and create the Desktop shortcut if supported.
> Leave my chats open and Discord disconnected.

Or download and review [install.sh](install.sh) or [install.ps1](install.ps1)
from this repository and run the appropriate command from its directory:

**macOS or Linux**

```sh
sh install.sh
```

**Windows PowerShell**

Review the downloaded script first. If you trust it and your organization
allows it, use this one-process execution policy for the installer only.
It does not change the machine policy or override Group Policy. If blocked,
ask your administrator for an approved installation path.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

These commands use the GitHub marketplace. For an unpublished checkout,
run the corresponding command from the repository root with `--local .`
(PowerShell: `-Local .`) appended. Codex rejects a different source for an
existing marketplace name. Inspect `codex plugin marketplace list --json`
before deciding which registration to keep.

### What gets installed

- The installer needs a plugin-capable Codex CLI and Git for the GitHub
  source. If needed, set `CODEX_DISCORD_CODEX` to the trusted CLI executable.
  It registers the marketplace, installs the plugin through Codex, and
  records the selected CLI for `serve` and `local`. The same override
  takes precedence at runtime.
- It looks for Codex's managed Python first, then the user's default Python
  (including an active Conda environment). Python 3.11+ with `venv` and
  `ensurepip` is required. If neither works, open Desktop to check for its
  runtime or supply a suitable executable via `CODEX_DISCORD_PYTHON`.
  This explicit path takes precedence. No system Python install is assumed.
- It creates a private environment under `~/.codex-discord`, installs the
  bridge there and verifies it. The printed bridge command also appears in
  `~/.codex-discord/runtime.json`. No shell activation or PATH edit is needed.
- When supported Desktop paths are detected it adds **ChatGPT with Discord**
  to your macOS Applications folder or the Windows Start menu and Desktop.
  On Windows it also refreshes an existing bridge taskbar shortcut if found.
  It never pins a new shortcut. Windows shortcuts use the installer's
  `pythonw.exe` and a small launcher beside `runtime.json` that follows
  the current private environment. The normal app stays unchanged.
  Linux supports CLI sessions only. For CLI-only setup use
  `--no-desktop` (PowerShell: `-NoDesktop`). For custom paths see the
  [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md#optional-shared-desktop-launch-experimental).

The Windows Store shortcut starts ChatGPT through its registered
`chatgpt-desktop.exe` alias. It verifies the registered Store package and
matches the CLI and three Windows helpers against the bundled files using
SHA-256. If Desktop's cache has no match after an update, the launcher
creates a verified copy under `~/.codex-discord/runtimes`. The first
launch can take a few seconds. Later launches reuse verification while
the package path and file metadata are unchanged.

Explicit Desktop paths stay pinned. If shortcut
setup fails after the bridge is verified, the CLI is ready. Correct the
reported Desktop issue and rerun the installer to refresh the shortcut.

Reload Codex when convenient. If Desktop uses a private server, save your
work, quit the app yourself and open **ChatGPT with Discord** to share one.
**The shared listener starts at launch, before Discord pairing.** It serves
all chats on that server. On Windows, sandboxed commands may reach loopback
even with network access disabled. Use a trusted local drive and protect
the private state directory from sandbox access. Never forward the port.
The shortcut does not automatically connect any conversation to Discord.

### Update or repair

For the GitHub source, run `codex plugin marketplace upgrade codex-discord`
to refresh the marketplace. Repeat the same installer command to verify
or repair the environment and refresh the shortcut. A working, up-to-date
environment is reused. A replacement is verified before switching. Previous
environment directories are retained for running sessions; remove an old
`env-*` directory only after checking it is inactive and no process uses it.
On Windows replace custom copies of pre-upgrade shortcuts that still
point directly into an old `env-*` directory. If you remove the Python
installation used for setup, rerun the installer and refresh those copies.
The installer never needs a Discord token. Bot credentials and message
receipts live separately in `~/.codex-discord-bridge`.
On Windows use the current bridge command for both Desktop and CLI
sessions. Bridges before 0.10.3 cannot open the new temporary server key.

## Connect a conversation

Choose a read-only or workspace-write conversation with approvals enabled
and sandbox network access disabled. Keep the bridge installation, state
and socket directory outside writable roots. On macOS the bridge recognizes
Codex's protected socket directory under `/private/tmp`. See [Security](SECURITY.md)
before sharing. The bridge itself needs network access to reach Discord.

Open the conversation you want to share and ask:

> Use $discord to check whether this conversation can connect, then guide me
> through pairing a private Discord channel.

The [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md)
covers runtime selection, server discovery, bot setup, credentials and
verification. A Desktop session with only standard I/O needs a new launch
using the [optional adapter](plugins/codex-discord/skills/discord/references/bridge.md#optional-shared-desktop-launch-experimental)
or a deliberate handoff to a shared CLI server. The adapter is experimental.

Installation alone starts nothing. Keep the first bridge process running.
Later connections on the same server register with that manager. Ask
`$discord` for status or to disconnect just this conversation. Closing the
manager disconnects all its channels.

[Architecture](docs/bridge.md) · [Security](SECURITY.md) · [Development](CONTRIBUTING.md) · [MIT license](LICENSE)
