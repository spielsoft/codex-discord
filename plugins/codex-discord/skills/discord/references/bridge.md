# Give one Codex conversation its own Discord channel

The plugin runs on the agent's computer. A separate bridge process connects
the local Codex session to Discord. Test in a private project with disposable
data and no hardware. Never paste a token into chat.

1. [Choose the conversation and sender](#1-check-the-target-before-touching-discord).
2. [Prepare Python and verify the live server](#2-prepare-the-runtime-on-the-agents-computer).
3. [Install a bot](#3-create-or-select-the-bot) and [limit channel access](#4-limit-access-to-the-intended-channel).
4. [Verify the bot](#5-enter-the-token-privately), [start or stop sharing](#6-share-a-session) and [check delivery](#7-verify-the-route).

## 1. Check the target before touching Discord

- Identify the computer, absolute project directory, and one intended Codex
  thread. Run the bridge on that computer. Only the bot application's personal
  owner can send input or respond to prompts.
- Both the local UI and the bridge must connect to the **same app-server
  process**. A UUID in a history picker does not provide that connection.
  Discover the running server from inside the intended conversation first.
  Neither a GUI nor a CLI guarantees a listener that another client can join.
- If the current chat has no accessible server endpoint, explain this before
  setup. Do not silently fork, switch agents, close the user's session or try
  to reopen it from another writer. For Desktop offer the optional shared
  launch below. Other choices are a new conversation or a CLI
  handoff after the operator releases the existing writer.
- For **another agent**, always choose a new private text channel and a
  different thread. Check that no other machine runs that route and no
  unrelated integration relays the chat. Leave other integrations alone.
- For **supervised remote experiments**, agree who supervises the run, who
  can intervene locally and what to do if communications fail. Keep interlocks
  and an emergency stop independent of Discord and Codex. A lost connection
  or stopped route can leave an instrument running.

### Choose the sender

- **Dedicated (default):** create a bot whose displayed name matches the
  conversation, or select a bot already dedicated to it. No sharing flag.
  A server nickname can override the bot name. Check the actual sender on the
  verification message before pairing. Do not rename a bot used elsewhere.
- **Shared (opt-in):** the same Discord sender appears across channels on
  this server. Ask before sharing that identity and its permissions. Each
  manager keeps one Discord connection per bot and dispatches by channel. Use
  `--share-bot` on **both probe and run for every participating route**.
  Sharing never enables remote approvals or relaxes channel privacy.
- A dedicated bridge blocks local reuse. On a conflict, leave the running
  bridge alone. Offer another bot or ask permission to restart the original
  route with sharing enabled. Never reset its token to pair a second channel.
  Local locks and login spacing only cover the same OS account and computer.
  On different machines coordinate assignments manually and stagger starts
  by at least six seconds per bot. See [Discord Gateway limits](https://docs.discord.com/developers/events/gateway#rate-limiting).

## 2. Prepare the runtime on the agent's computer

Resolve the trusted **plugin root** containing `setup_bridge.py` (two levels
above this skill). The installer prints the absolute bridge command and
records it as `command` in `~/.codex-discord/runtime.json`. This is installation
metadata, not the private bot directory. Read only the installation metadata.
The command and Python should be siblings in the recorded per-user environment
under `~/.codex-discord`, not paths inside a project or a plugin cache.

Use the recorded private Python from the plugin root to check installation:

```sh
PRIVATE_PYTHON -I -B setup_bridge.py --check
```

If the record or interpreter is missing, or verification fails, offer to run
the [installer](https://github.com/SpielSoft/codex-discord#quickstart)
again with permission. Keep the original marketplace source. If the host
provides a dependency resolver (e.g. `codex_app.load_workspace_dependencies`),
pass its Python path as `CODEX_DISCORD_PYTHON` for setup only. Otherwise let
the native installer select Codex's bundled Python or a compatible default.

If the plugin is already installed through Codex and you only need the
private environment, run `HOST_PYTHON -I -B setup_bridge.py --no-desktop`
from the plugin root with permission, using the same selection order and
Python 3.11+ with venv and ensurepip. Never install packages directly into
the selected interpreter. If the host forbids local installs, stop.

Replace `BRIDGE` throughout with the absolute verified command. Quote paths;
in PowerShell use `& "path to executable"`. No activation or project switch
is required. Start with a check in the intended conversation:

```sh
BRIDGE check
```

Ask before changing permissions. For probe and sharing consent, follow
[section 5](#5-enter-the-token-privately). Replace `PROJECT_PATH` with the
intended absolute project directory. Replace `ENDPOINT` with the exact
option reported by `check`: either `--port PORT` or `--unix-socket "ABSOLUTE_PATH"`.
Keep that option even when issuing commands from a different terminal.

### Confirm the running thread before setting up Discord

From the intended conversation, run the check above without flags. It uses
`CODEX_THREAD_ID` and the launching Codex process. If no app-server ancestor
is visible, a private standard Codex Unix socket is a candidate on macOS.
Only a matching entry in the server's live thread list permits setup.

From a separate terminal, supply the UUID and known endpoint explicitly.
For a new shared CLI session, first complete steps 1–2 of section 6 with
permission. Use the actual port or substitute the private socket option:

```sh
BRIDGE check --thread THREAD_UUID --port 46137
```

The check never reads chat content, resumes a thread, connects to Discord
or requests a bot token.

- **Loaded:** run `BRIDGE status ENDPOINT`.
  If already paired, verify the channel and approval mode. No further
  setup is needed. Otherwise proceed. Live attachment still checks the
  project and sandbox.
- **Private standard I/O or listener disabled:** no address is advertised
  for another client. Leave the chat open. For Desktop stdio see below.
  Do not override a deliberately disabled listener or start another writer.
- **Not loaded:** that server cannot currently share the intended thread.
  Stop and explain the handoff choices in section 1.
- **Unreachable or missing server key:** the thread's location is unknown.
  Check the endpoint and local access. Do not infer that the thread is absent.

### Optional shared Desktop launch (experimental)

When Desktop owns a private stdio server, this option keeps Desktop in
charge of starting its bundled Codex runtime. A local adapter connects the
GUI and the bridge to that server. No separate server command, global
environment change, shell profile edit or chat migration is required.
The startup override is undocumented and can change with app updates.
This affects **all local chats using that server**, even though Discord
delivery still requires an explicit route per thread. Never expose the
listener or share the private directory. Use a trusted computer only.

1. Ask whether the operator wants a single shared launch. Let existing work
   finish first. Don't close Desktop, enable remote control or change
   another integration. Use a hardware-free test project for verification.
2. Find **ChatGPT with Discord** in the user's Applications folder on macOS.
   On Windows check the Start menu and Desktop. If missing, ask to rerun
   the same installer without the CLI-only option. For a nonstandard macOS location use
   `sh install.sh --app "/absolute/path/ChatGPT.app"`. On Windows, if
   automatic discovery misses Desktop, specify both the installed Desktop
   executable and its **own** bundled runtime, not an unrelated CLI. First
   review the trusted installer. Use this process-only policy only where
   allowed; if blocked by organization policy, ask your administrator.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -App "APP_EXE" -Runtime "BUNDLED_CODEX_EXE"
   ```

   Preserve `--local PATH` (first option) or `-Local PATH` for a local checkout.
   For the ChatGPT Windows Store app, prefer automatic discovery. It needs
   the registered `chatgpt-desktop.exe` app execution alias. The launcher
   validates the package and checks the cached CLI and three Windows helpers
   against the bundled files by SHA-256. If no build matches it provisions
   a verified copy under `~/.codex-discord/runtimes`. If provisioning fails,
   check disk space and let any Store update finish before retrying.
   Do not point either override into the protected
   WindowsApps package directory. Explicit paths stay pinned. Rerun setup
   if those files move. Older packages named `Codex.exe` keep their
   original executable and bundled CLI paths.
3. The installer checks paths and running Desktop processes for this
   account before creating the shortcut. To repeat that check, use
   `codex-discord-desktop --check` beside the verified bridge command,
   with `--app` and `--runtime` when needed. Other signed-in users can leave
   their copies of ChatGPT open.
4. Give the operator the shortcut location **before** quitting. When
   ready, the operator fully quits ChatGPT and opens **ChatGPT with Discord**.
   Do not open the ordinary app first.

5. Reopen the intended conversation in Desktop. Run `bridge check` from
   that chat, with no flags. Expect a private Unix socket on macOS or an
   authenticated loopback port on Windows. Verify ordinary desktop tools
   still work. If the host denies local socket access, request a scoped
   check through its normal approval path. If still private or unverified,
   stop; do not set up Discord or use a different daemon.
6. Use the reported endpoint throughout setup, including the probe and
   `run`. Skip server and CLI startup in section 6. Verify that messages
   and approvals actually appear in the open GUI **without reopening it**.
   A thread ID match alone does not prove the GUI refreshes.

**Rollback:** let work finish, stop sharing, quit Desktop, and reopen the
ordinary app icon. No uninstaller or settings reset is needed. The adapter
does not auto-start or reconnect Discord routes. A new shared launch gets
a new endpoint; repeat the check. If the GUI won't start, launch normally
without the adapter and report the versions without posting private logs.

## 3. Create or select the bot

If the selected bot is already installed on this server, verify the IDs and
Message Content Intent, then skip the invitation and go to channel permissions.

1. Sign into the [Discord Developer Portal](https://discord.com/developers/applications)
   with the operator's account. Choose **New Application**, give the agent a
   distinct name, use personal ownership (not a team), review Discord's terms,
   and create the application. For an existing bot, select its app
   instead. Avoid resetting a token that another integration uses.
2. Under **General Information**, check the name and copy **Application ID**.
   Under **Bot**, enable **Message Content Intent** in Privileged Gateway
   Intents and save. Leave Presence and Server Members intents off. Normal
   channel messages require message content even without a mention.
   For remote approvals check that **Interactions Endpoint URL** under
   **General Information** is empty. An existing endpoint receives clicks
   [instead of the Gateway](https://docs.discord.com/developers/interactions/receiving-and-responding).
   Leave it intact; choose a separate bot or decide locally instead.
3. In **Installation**, enable **Guild Install** (Discord calls an existing
   server a guild). Select **Discord Provided Link**. Under **Default Install
   Settings → Guild Install → Scopes**, include `bot` and
   `applications.commands`. Commands alone do not add the bot. Request
   no extra server-wide permissions, especially not Administrator. Save.
4. Copy and open the install link while signed in with a server owner or
   someone with **Manage Server**. Choose **Add to Server**, select the
   intended existing server, then **Continue** and **Authorize**. Do not
   choose a personal install. Complete any Discord verification yourself.
   If the browser stalls at “Opening Discord App,” quit desktop Discord and
   reopen the invitation in the signed-in browser. Check the bot appears
   under the server's members or integrations. Offline is normal until startup.
5. In Discord **User Settings → Advanced**, enable **Developer Mode**. Use
   the context menus to copy the server ID (`SERVER_ID`), bot's user ID
   (`BOT_ID`; verify against the application), and your own user ID
   (`OWNER_ID`, the application owner, not necessarily the server owner).
   Use numeric IDs, not names, invitation codes or tokens. See
   [Discord's ID guide](https://support.discord.com/hc/en-us/articles/206346498-Where-can-I-find-my-User-Server-Message-ID).

## 4. Limit access to the intended channel

1. On the existing server choose **Create Channel → Text**, enable **Private
   Channel**, name it for the agent, and add the operator and the bot. For
   an existing channel use **Edit Channel → Permissions**. Do not make a
   shared channel private without checking who would lose access.
2. Under **Advanced Permissions**, select `@everyone` and explicitly deny
   **View Channel**. Use **Add members or roles** or the **+** to select
   the individual bot. Allow **View Channel** and **Send Messages** for the
   bot. Give the operator the same access. Save changes. No channel management,
   message management or history backfill is required.
3. Review other allowed roles, individual overrides and category sync. The
   bridge checks the default role, not every possible reader. Administrators
   retain access. An invitation with zero extra permissions still inherits
   `@everyone` access elsewhere. Preserve other paired channels when sharing.
   With permission, deny the bot **View Channel** on unrelated
   categories and unsynced channels it could otherwise see. Check the
   intended channel separately after any sync. Avoid changing unrelated
   members' access. See [Discord permissions](https://support.discord.com/hc/en-us/articles/206029707-Setting-Up-Permissions-FAQ).
4. Right-click the new channel and **Copy Channel ID** (`CHANNEL_ID`). Do
   not use a forum, thread or DM. Compare the server and channel IDs with
   the last two numbers in the channel link.

## 5. Enter the token privately

**Agree on the scope before probing.** Identify the conversation, bot,
Discord server and channel. For live pairing, ask once for permission to
send one visible verification message and start two-way sharing with that
private channel if verification succeeds. Explain that new local messages,
final replies and permission prompts will appear there. Decisions stay
local unless separately authorized. Honor existing consent for that exact
pairing. For a test only, get permission for just the verification message.

For a remembered bot on this account, skip token setup. Probe the **new**
channel with the same bot ID and without `--remember`. Append `--share-bot`
when sharing. If the token is missing, have the operator retrieve it from
their password manager; do not regenerate it to add a channel.

Discord needs the token to connect and authorize messages, including after a
restart. On the bot's **Bot** page, use **Reset Token** only when a new token
is needed. It invalidates the previous one. Keep the token in your password
manager. [Discord's bot setup](https://docs.discord.com/developers/quick-start/getting-started)
explains why you can't display it again later.

For a new token, offer to remember it as a plain-text file under the
operator's account. Use `--remember` only if they agree. This storage
choice does not authorize sharing. Prepare the command with real paths
and numeric IDs for the operator to run in an interactive local terminal.
The operator pastes the token only at the hidden
prompt. Never request it in chat, include it in a command or inspect the file.

```sh
BRIDGE probe ENDPOINT --remember --project "PROJECT_PATH" --bot BOT_ID --guild SERVER_ID --channel CHANNEL_ID
```

The probe returns a message ID after the Gateway confirms receipt. It
does not attach Codex. Check the sender, bot ID and channel against the
agreed pairing. If the operator ran the command, ask only for the
nonsecret result if needed, not another approval.
Review access warnings; other intentionally paired channels are expected
for a shared bot.

- **Live pairing authorized:** if verification succeeds and the pairing
  matches, proceed immediately to [section 6](#6-share-a-session), then
  check `status`. Do not ask again or send another probe.
- **Probe only:** report the message ID and that the probe did not start
  sharing. A public channel can be tested but cannot be used for live sharing.
- **Unconfirmed result, changed target or unexpected access:** pause and
  explain what needs resolving. Never switch channels or retry blindly.

### Token storage and rotation

- Only a successful probe with `--remember` saves a new token. The file is
  `.codex-discord-bridge/bot-BOT_ID.key` under the operator's home. Existing
  files are reused automatically by `probe` and `run`, never overwritten.
  No password manager or Keychain lookup is required.
- On macOS the directory and file use 0700 and 0600. On Windows check that
  the directory inherits access only for the operator and trusted system
  administrators. Use a local, non-synced profile. Processes running as this
  user may read the file. Use a separate account if that is unacceptable.
- For an existing single-line UTF-8 file (with or without a BOM) on a private disk, supply
  `--token-file "ABSOLUTE_PATH"` to both commands instead of `--remember`.
  Keep it outside the checkout and project. For memory-only use with no
  stored token, omit both flags. Skip the probe only if the operator
  explicitly requested a direct live launch without a test message.
- To rotate, stop sharing, generate the replacement in Discord, update your
  password manager and move the exact old bot file out of the way before
  repeating the verified setup.

## 6. Share a session

Use a read-only or workspace-write sandbox with approvals enabled and network
access disabled. Run the bridge outside that sandbox, on the same trusted
computer. The project and other writable roots must not overlap
`~/.codex-discord`, `~/.codex-discord-bridge` or the socket directory.
On macOS, Codex can resolve the launcher's link to a protected socket in
`/private/tmp/codex-daemon-UID/`. A general `/tmp` grant alone does not
make that socket writable. Use the verified endpoint as reported. Do not
move the socket, change its permissions or substitute a different server.
If the sandbox blocks a local check, use a narrowly approved check or
the operator's terminal. Do not enable networking for the conversation.

If the conversation is already loaded on a verified server, skip to step 3.
On Windows, add `--start-server` to the `local` command in step 2 to start a
new server and interactive CLI in one terminal. The authenticated
server runs in the background until this CLI exits. Closing it disconnects
every route on that server. Check the new thread as described in step 2.

To keep the server running independently, use two terminals as described
below. Use a separate terminal for the Discord relay. For a new CLI
server the default port is 46137. To change it, pass the same `--port PORT`
to `serve`, `local` and `check`.

1. For a new server only, use the same CLI as `serve` and `local`: the
   absolute `CODEX_DISCORD_CODEX` override, otherwise the `codex` path in
   `~/.codex-discord/runtime.json`, or `codex` on PATH if neither is set.
   Rerun the installer if the selected CLI moved. Substitute that executable
   for `CODEX_CLI` below. Confirm sign-in and check `CODEX_CLI app-server --help`
   and `CODEX_CLI --help` for `--ws-auth`, `--ws-token-sha256`, `--remote` and
   `--remote-auth-token-env`. Start one authenticated loopback server:
   `BRIDGE serve`. Keep this terminal open. On Windows wait for “Server ready”.
2. Start the normal terminal UI against that server:
   `BRIDGE local --project "PROJECT_PATH"`. To resume a saved chat,
   use the original project, close any independent writer first and add
   `--thread THREAD_UUID`. For a new chat send a first message locally,
   then use `/status` to find the session ID.
   Return to section 2 to check the endpoint before configuring Discord.
3. For authorized live sharing, verify the active chat and working directory
   still match the agreed pairing, then start the route:

```sh
BRIDGE run ENDPOINT --project "PROJECT_PATH" --thread THREAD_UUID --bot BOT_ID --guild SERVER_ID --channel CHANNEL_ID --user OWNER_ID
```

For a shared identity, append `--share-bot` to the run command too.

- **Registered bridge PID:** this first invocation hosts the manager. Leave
  the terminal running even if you later disconnect its original thread.
- **Existing bridge:** the caller registered with the running manager and
  exits. Check `status` for the PID, thread, bot, channel and approval mode.
- **Already registered:** no duplicate was created. Verify the reported
  phase is live. Conflicts do not replace existing settings. If a request
  times out check `status` before retrying.

For another conversation, repeat only the missing steps on the same server.
Do not stop another server or remove its live key. A different endpoint has
its own manager.

### Decide where to review requests

Leave both flags off by default. Pairing alone never authorizes remote
decisions. If requested, confirm which mode the owner wants unless already
specified. Append at most one flag to `run`. To change modes, stop only
that route and run it again.

- `--approvals` enables one-time decisions for eligible local commands.
- `--all-approvals` requires separate explicit authorization. It also offers
  supported file changes, permission grants, command and network rules,
  questions and MCP requests. Explain that reviews can disclose file contents
  and form values. Session grants can affect later turns. Saved rules can
  persist after disconnect. Choose the narrowest scope and verify the target
  and duration before confirming.

Read the entire screened JSON request, including all numbered parts of long
reviews. Controls are bound to the owner, channel, message and pending request.
They expire after five minutes. In either remote mode the owner can send
`!pending` to refresh outstanding reviews. This replaces the old controls.
It never authorizes work or retries a submitted decision. If delivery is
uncertain, check Codex locally before taking another action.

For questions, use the offered options or free text when allowed. For MCP
forms, use the declared values and enter a multiselect as a JSON array such
as `["red", "blue"]`. Review the final values before submitting. Keep secrets,
authentication codes and device verification local. A bare HTTPS origin may
be acknowledged separately after opening it externally. Complete other URL
requests locally. For unsupported prompts, use Codex directly. See the
[approval coverage guide](https://github.com/SpielSoft/codex-discord/blob/main/docs/approval-coverage.md).

### Inspect or stop sharing

Closing the chat UI alone does not stop sharing. In a separate terminal,
check the thread ID, stop that route, then verify
that it is absent:

```sh
BRIDGE status ENDPOINT
BRIDGE stop ENDPOINT --thread THREAD_UUID
BRIDGE status ENDPOINT
```

The manager exits after the last route stops, with a nonzero exit code if
that route failed. Ctrl+C in the manager terminal
stops **every route on that manager**. Do not use it to remove one pairing.

## 7. Verify the route

Confirm `status` reports the intended thread, channel, user and a live route.
From the owner's Discord account, ask about a harmless detail already in
the conversation before sharing began. No bot mention is necessary. Verify
that the question appears once in the open local conversation and the
completed answer appears once in Discord. Then send a local message and
confirm it appears in the paired channel. Do not use sensitive information.

With the operator's permission, test remote decisions with a harmless request
and no hardware. Confirm the same prompt appears locally and in Discord,
then decline it on one side and check that the other prompt retires. If Codex
handles the request without a human prompt, remote approval remains unverified.

### Troubleshooting

Use an interactive terminal for hidden token entry. On Windows, if the
prompt reports a Ctrl+V character, use the terminal's Paste command. Paste
only the token, without quotes or a Bot prefix. No characters should echo.
If the terminal cannot hide input, use a private token file as described
above. Never send tokens or console captures containing them to the agent.

If the bot is online but silent, check ownership, Message Content Intent,
the exact channel and whether `run` is still active. If it can't see the server,
verify **Guild Install** included the bot. For denied channel access check
member overrides, not the token. If another writer owns the chat, verify
the server again rather than starting a second writer.

A server key is temporary and separate from the bot token. On Windows,
Desktop and CLI servers launched with 0.10.3 or later need a bridge from
0.10.3 or later to read the key. Use the private command in the current
installation record. If you find a stale `server-PORT.key`, confirm
that no server still owns that port before removing that specific key,
or choose another port. Removing a bot or
rotating its token affects every route using that identity.

## What gets through

- New plain messages from the configured owner start a turn, or steer the
  specific active turn. No mention needed. No DMs, threads, webhooks, bots,
  attachment handling, history replay or edit replay. In remote decision
  modes the exact message `!pending` refreshes reviews instead of prompting Codex.
- New local user text and completed assistant replies mirror automatically.
  No intermediate commentary, tool logs or history import. Long messages split.
  Mention notifications are disabled. A basic secret filter is best effort;
  only use a chat whose contents, command details and paths may go to Discord.
- Chat text never approves requests. Normal conversation can still prompt
  work within Codex's existing permissions. Blocking requests pause ordinary
  input until resolved. Codex can also ask a nonblocking question.
- The bridge records inbound message IDs before submission. If it says
  **Message not submitted**, the route stays open. Resend as a new message.
  For **Delivery unconfirmed**, check the local chat and bridge status first.
- During a short Discord interruption, `status` reports **suspended**.
  Decisions stay local. After rechecking channel access, the bridge delivers
  queued replies and processes any recent messages Discord redelivers.
  Messages older than two minutes require a new message from the owner.
  A five-minute pause, changed channel overrides or a full queue stops sharing.
- If the Discord connection ends or a send fails temporarily, the bridge
  tries up to three fresh connections. Check both clients for missed messages;
  it does not retry uncertain submissions. Losing the Codex connection stops
  the affected route. After a process crash, repeat `run` for each route.
  Stale buttons cannot authorize a new request.
