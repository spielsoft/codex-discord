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
or the socket directory. On Linux and macOS the check resolves Codex's socket link
and accounts for the [protected daemon directory](../SECURITY.md#local-trust-boundary)
within `/tmp`. The Codex reader checks reported settings changes
even when Discord delivery is paused.
It identifies any active turn without replaying prior messages. A different
project or an incompatible settings update stops sharing.

### Desktop and CLI

The local UI and bridge must reach the same app-server process. For CLI
sessions, first check whether the existing daemon already hosts the thread.
For a fresh server, `serve` starts an authenticated loopback listener and
`local` connects the CLI with `--remote`. The client passes the project
explicitly with `--cd` because the server has its own working directory.
An existing private standard I/O connection cannot accept a second client.

For Desktop, the optional [launcher](../plugins/codex-discord/bridge/desktop.py)
sets a runtime override for one launch. It adapts ordinary app-server stdio
startup and passes helper invocations to the native executable. The
[relay](../plugins/codex-discord/bridge/relay.py) forwards JSON lines between
Desktop and the bundled server over a private Unix socket on macOS or
authenticated loopback on Windows. It does not make approval decisions.
This uses an undocumented Desktop startup option; verify after app updates.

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

An outstanding request blocks new Discord input. With `--approvals`, an
eligible command can be decided once using a message-bound button. A local
decision, a completed turn or a stopped route invalidates the controls.
Only Codex resolves the request. Other prompts require local attention.

During a resumable Discord interruption, `status` reports `suspended`.
The bridge keeps the Codex connection and pauses each route's bounded
queue. Buttons are unavailable. On resume or a fresh Ready event, the
bridge looks up the channel again and verifies the original permission
overrides before processing queued messages. A mismatch, queue overflow
or a pause lasting five minutes stops the route. Discord can redeliver
recent messages on resume; messages older than two minutes at processing
time are refused. No chat history is fetched.

Discord can also mark an individual server unavailable while the bot
remains connected. The bridge stops routes for that server because it
can no longer verify channel access. Check permissions and reconnect those
routes when the server returns. Routes on other servers stay active.

A terminated Gateway connection or transient Discord send failure can trigger
up to three reconnect attempts, with delays of 2, 4 and 8 seconds. Each
attempt rechecks the bot, channel and thread. A successful attachment resets
the count. A fresh connection cannot recover missed messages. An uncertain
submission stops the route without retrying. If the Codex connection closes, verify the endpoint again
before reconnecting.
