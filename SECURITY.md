# Security

Sharing gives the Discord application's owner the ability to prompt a real
local agent. Commands permitted by the current sandbox can run without any
additional prompt. Use a dedicated account, a low-risk project and one
private text channel per agent. Do not pair equipment-control sessions.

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

## Local trust boundary

The operator must keep sandboxed commands from connecting to the shared
server or modifying files the bridge trusts. The bridge depends on Codex
and the OS to enforce this. A local key can be readable by the same user
even in a sandbox, and a Unix socket has no separate bearer token. Do not
use a sandbox that grants access to the endpoint or allows changes to the
bridge, its state, or its socket directory.

At attach and on reported thread settings changes, the bridge requires
read-only or workspace-write mode, approvals enabled and network access
disabled. For workspace-write it checks the project, reported writable
roots and applicable temporary directories against both private directories
and the Unix socket directory. These checks do not prove OS isolation or
cover unreported per-turn overrides, other threads on the same server,
or commands you approve to run outside the sandbox. Stop sharing before
changing permissions. Never grant the agent unrestricted access to the
server or its keys to make pairing work.

Codex puts its Unix socket in a [reserved per-user directory](https://github.com/openai/codex/blob/main/codex-rs/uds/src/daemon_directory.rs)
named `codex-daemon-UID` under `/tmp` on Linux or `/private/tmp` on macOS.
The [Linux bubblewrap sandbox](https://github.com/openai/codex/blob/main/codex-rs/linux-sandbox/src/bwrap.rs)
masks that directory. The [macOS Seatbelt policy](https://github.com/openai/codex/blob/main/codex-rs/sandboxing/src/seatbelt_daemon.rs)
denies access to it. Use the daemon only with a Codex build that enforces
this protection. The bridge recognizes this exclusion only for the general `/tmp`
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

The optional Desktop launcher changes the transport for the whole server,
not just the paired chat. Any client with access to that endpoint can act
as a Codex client independently of the bot's channel restrictions. macOS
advertises a temporary socket path inside `~/.codex-discord-bridge` that
Codex can link to the reserved directory above. Windows uses a
random authenticated loopback port and a temporary key in the user state
directory. The relay checks that its child or a descendant owns the listener
before sending the key. Protect that directory's inherited permissions. Never forward
these endpoints. If the adapter crashes, verify the server has stopped
before removing any stale key. Use a dedicated trusted runtime, don't
point the launcher at downloaded replacement binaries, and do not use it
on production equipment. Reopening the normal app skips the adapter.

Remote buttons are optional, one-time and bound to the owner and pending
request. Review unsupported decisions locally. Stop the bridge immediately
if access is in doubt. Revoke Discord access, rotate the token and review
both clients for unexpected actions. See the [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md).

Report suspected vulnerabilities privately to spielman@spielsoft.com.
Use a synthetic reproduction. Never include live identifiers, credentials,
chat logs or screenshots containing private data.
