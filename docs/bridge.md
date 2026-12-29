# How the bridge works

A **route** pairs one loaded Codex thread and its project directory with one
private Discord text channel, bot and operator. The operator is the personal
owner of the Discord application. The channel determines the destination;
the agent does not choose where to send a reply.

See the [pairing guide](../plugins/codex-discord/skills/discord/references/bridge.md)
for commands and [security](../SECURITY.md) for access requirements. The
implementation lives in [the plugin](../plugins/codex-discord/bridge).

## Finding the right conversation

`check` looks for the launching Codex process and its listener. With no
app-server ancestor, it can check the standard private Unix socket. For
an explicit endpoint, use a private socket or an authenticated loopback
port with the corresponding local server key. The bridge requires a match
in `thread/loaded/list`; a saved conversation ID alone is insufficient.

`run` repeats the check before requesting Discord credentials. When attaching,
it checks the thread ID and project directory, subscribes using `thread/resume`
and verifies a read-only or workspace-write sandbox with approvals enabled,
network access off and no writable roots overlapping private bridge storage
or the socket directory. On macOS the check resolves Codex's socket link
and accounts for the [protected daemon directory](../SECURITY.md#local-trust-boundary)
within `/tmp`. The Codex reader checks reported settings changes
even when Discord delivery is paused.
It identifies any active turn without replaying prior messages. A different
project or an incompatible settings update stops sharing.

### Desktop and CLI

The local UI and bridge must reach the same app-server process. For CLI
sessions, `serve` starts a local authenticated server and `local` connects
the CLI. An existing private standard I/O connection cannot accept a second
client.

For Desktop, the optional [launcher](../plugins/codex-discord/bridge/desktop.py)
sets a runtime override for one launch. It adapts ordinary app-server stdio
startup and passes helper invocations to the native executable. The
[relay](../plugins/codex-discord/bridge/relay.py) forwards JSON lines between
Desktop and the bundled server over a private Unix socket on macOS or
authenticated loopback on Windows. It does not make approval decisions.
This uses an undocumented Desktop startup option; verify after app updates.

Windows shortcuts run a small script next to `runtime.json` with the
installer's windowless Python. The script validates the selected private
environment before starting its GUI entry point. A Store launch reads the
registered alias and checks the package identity, including for running
instances from an earlier build. The CLI and helper files are verified
together. The local `desktop-runtime.json` record caches verification
metadata only. Discovery always supplies the executable paths.
The adapter scopes Windows job cleanup to the shared server and known
short-lived startup or foreground executor calls. Daemon commands and
unrecognized helpers retain their normal lifetimes.

## Sharing a server

- The first `run` holds a per-endpoint SQLite lock and hosts the manager.
  Other callers authenticate over loopback, register their route and exit.
  An identical pairing returns its current status. Conflicting settings
  never replace an active route.
- The manager owns one Gateway connection per bot and a separate Codex
  connection and event queue per route. Bot reuse requires `--share-bot` on
  all participants. Locks prevent two local routes from claiming the same
  channel or thread, including across managers under the same OS account.
- Token prompts and standalone probes do not hold the manager election lock.
  `stop --thread` removes one route. The manager exits successfully after
  the last operator stop, or with an error if the last route failed.
  Quitting the manager stops all its routes. Saved credentials and message
  receipts survive; route registrations do not.

## Message and approval flow

Only the owner's plain text in the paired channel can start a turn or steer
the active one. The bridge records each accepted message ID in SQLite before
submission. It marks Discord input with a client ID to avoid echoing it.
Local user text and the completed reply mirror automatically. Commentary,
partial answers and tool output stay local.

If Codex rejects input because the targeted turn has ended, the bridge
reports that nothing was submitted and still delivers the completed answer.
It never applies that message to a different turn. On a timeout or internal
error, delivery is uncertain: check the local chat before resending.

Requests block ordinary Discord input unless Codex marks a question as
nonblocking. Decisions stay local by default. With `--approvals` the owner
can decide eligible local commands once. The separate `--all-approvals`
mode adds supported file, permission, policy, question and MCP controls.
See [approval coverage](approval-coverage.md) for the exact scope.

The bridge screens the complete request before splitting long JSON reviews
across messages. It enables controls after delivery and binds each review to
the pending request, channel, message and owner. Chat text never becomes an
approval. The bridge validates form answers and builds typed replies from the
reviewed schema. Only Codex resolves the request.

Controls expire after five minutes. In either remote mode, the owner can send
`!pending` to replace controls for outstanding requests. A submitted decision
is never retried automatically or by `!pending`. A resolution, the end of the
associated turn or a stopped route retires controls. A standalone MCP
request without a turn ID survives unrelated turn completion.

During a resumable Discord interruption, `status` reports `suspended`.
The bridge keeps the Codex connection and pauses each route's bounded
queue. Buttons are unavailable. On resume or a fresh Ready event, the
bridge looks up the channel again and verifies the original permission
overrides before processing queued messages. A mismatch, queue overflow
or a pause lasting five minutes stops the route. Discord can redeliver
recent messages on resume; messages older than two minutes at processing
time are refused. No chat history is fetched.

A lost Gateway, transient Discord send failure or closed Codex socket can trigger
up to three reconnect attempts, with delays of 2, 4 and 8 seconds. Each
attempt rechecks the bot, channel and thread. A successful attachment resets
the count. A fresh connection cannot recover missed messages. An uncertain
message submission stops the route without retrying. A new attachment uses the
same authenticated endpoint and requires the original thread to remain loaded.
Only requests replayed by Codex can regain controls. The bridge never sends a
cached decision on reconnect. If the server has gone away or the original
thread cannot be verified, check the local session before pairing again.
