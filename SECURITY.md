# Security

Sharing gives the Discord application's owner the ability to prompt a real
local agent. Commands permitted by the current sandbox can run without any
additional prompt. Use a dedicated account, a low-risk project and one
private text channel per agent for initial testing.

Prefer dedicated bots for distinct sender names and permissions. With
`--share-bot`, each connection can receive events for every channel the bot
can see. Local filtering keeps conversations separate, but a token holder
can act as that bot across all its channels. Share only among trusted
machines. Local bot, channel and thread locks do not span computers or users.

Everyone who can see the channel, including server administrators, can see
mirrored content. Review channel access, command arguments, project paths
and integrations before sharing. Filtering is best effort, not a guarantee.
On reconnect the bridge checks the selected channel's current permission
overrides against the original pairing. This detects changed overrides,
not changes in who holds a role. The bot does not request the members
intent. Administrator access bypasses channel overrides. Review role
membership and server administrators separately.

## Remote decisions

Decide locally by default. Enable `--approvals` only for one-time decisions
on eligible local commands. Choose `--all-approvals` separately if the owner
also needs broader controls. These may expose file contents, arguments,
hosts and form values to Discord. A compromised owner account can use any
enabled control. Screened requests can still contain sensitive information.
Never enter credentials or authentication codes in Discord.

Read every part of a review. Check the target, requested access and duration.
Prefer the smallest necessary grant. A session grant can affect later work,
and a saved command or network rule can persist after disconnect. Stopping
the bridge does not reverse a grant. Inspect and revoke it locally in Codex.
Use the [coverage guide](docs/approval-coverage.md) to identify decisions that
require local review.

## Supervised experiments

Test the route with disposable data and no hardware connected. Before a
remote experiment, agree who supervises it, who can intervene locally and
what to do if communications fail. Keep hardware interlocks and an emergency
stop independent of the bridge, Codex and Discord. Messages can be delayed,
lost or delivered after reconnection. Stopping a route, interrupting a turn
or losing contact does not guarantee that a running process or instrument stops.

## Local trust boundary

The bridge assumes a trusted local disk and OS account. Do not sync the
state directory, forward ports or share credentials. Sandboxed commands
must not be able to act as a client or change files the bridge trusts.
A Unix socket has no separate bearer token, so the sandbox must block
access to the socket itself. For authenticated loopback, never allow a
sandbox to both reach the listener and read the credential. Keep bot
credentials and manager records out of sandbox access too.

**This boundary applies from the moment a shared server starts**, even
without a bot or an active route. On Windows with CLI 0.178.0 and
0.179.0-alpha.5.1 in the unelevated sandbox, both read-only and
workspace-write commands reached a disposable loopback listener. Neither
could read a marker in a private stand-in directory or write to sibling state, environment
and socket directories. The disposable app server rejected an unauthenticated
connection. These tests do not certify the permissions of an existing
installation. See [the sandbox test](CONTRIBUTING.md) before sharing.

At attach and on reported thread settings changes, the bridge requires
read-only or workspace-write mode, approvals enabled and network access
disabled. For workspace-write it checks the project, reported writable
roots and applicable temporary directories against both private directories
and the Unix socket directory. These checks do not prove OS isolation or
cover unreported per-turn overrides, other threads on the same server,
or commands you approve to run outside the sandbox. Stop sharing before
changing permissions. Never grant the agent unrestricted access to the
server or its keys to make pairing work.

On macOS, Codex puts the actual socket in its [reserved per-user directory](https://github.com/openai/codex/blob/main/codex-rs/uds/src/daemon_directory.rs)
under `/private/tmp`. Its [sandbox rules](https://github.com/openai/codex/blob/main/codex-rs/sandboxing/src/seatbelt_daemon.rs)
deny reads, writes and Unix socket connections there even when `/tmp` is
writable. The bridge recognizes this exclusion only for the general `/tmp`
grant, a current-user directory (0700) and a current-user socket (0600)
with Codex's expected name. An explicit writable root inside that directory
still blocks pairing. Ordinary temporary sockets get no exception.

## Credentials and endpoints

The bridge stores per-user state in `.codex-discord-bridge` under the home
directory, outside the project. With `probe --remember`, it saves a plain-text
`bot-BOT_ID.key` per bot, shared across local workspaces and clients. Do not
paste tokens in chat or pass them on a command line. Use the hidden prompt.
On Unix the directory and key files must be private to the current user.
On Windows restrict inherited access to the operator and trusted system
administrators. Processes running as that user may read these files.
Use a local, non-synced directory. The message receipt database contains
Discord message IDs, not message bodies. Stopping a route does not erase
credentials, receipts or messages already delivered to Discord.

Discovery reads the launching Codex process's arguments locally to identify
its listener. It does not print or persist the command line. It checks a
candidate against the server's loaded thread IDs without reading the chat.
Use only an endpoint you trust: a local process running as you can impersonate
a server. Never redirect the bridge to an untrusted socket.

The manager publishes a temporary control port and random authentication
key inside the same private directory. Control requests use authenticated
loopback only. Treat control records like credentials: they allow registering
and stopping routes. No Discord token is stored in those records. Never
share the directory between computers or unrelated operating-system users.

The optional Desktop launcher changes the transport for the whole server.
Clients with the Windows credential or access to the macOS socket can
act independently of the bot's channel restrictions. macOS
advertises a temporary socket path inside `~/.codex-discord-bridge` that
Codex can link to the reserved directory above. Windows uses a
random authenticated loopback port and a temporary key in the user state
directory. The relay checks that its child or a descendant owns the listener
before sending the key. Windows removes each new Desktop or CLI `serve`
key when the last handle closes, including after forced shutdown. The
bridge never sweeps existing keys. Verify the server has stopped before
removing any stale key. Use a dedicated trusted runtime. Never point the
launcher at downloaded replacement binaries. Reopening the normal app skips
the adapter.

## Incident response

Stop the bridge immediately if access is in doubt. Revoke Discord access,
rotate the token and review
both clients for unexpected actions. See the [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md).

Report suspected vulnerabilities privately to spielman@spielsoft.com.
Use a synthetic reproduction. Never include live identifiers, credentials,
chat logs or screenshots containing private data.
