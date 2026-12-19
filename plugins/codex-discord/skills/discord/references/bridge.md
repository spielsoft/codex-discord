# Give one Codex conversation its own Discord channel

Installing the plugin supplies the files; a separate running process receives
messages. Use a private test project without credentials or equipment first.

## 1. Check the target before touching Discord

- Identify the computer, absolute project directory, and one intended Codex
  thread. Run the bridge on that computer. Only the bot application's personal
  owner can send input or respond to prompts.
- Both the local UI and the bridge must connect to the **same app-server
  process**. A UUID in a history picker does not provide that connection.
  The supported startup path below uses the CLI. On macOS an existing trusted
  private Unix socket is another option. There is no automatic attachment
  to an arbitrary open ChatGPT desktop conversation.
- If the current chat has no accessible server endpoint, explain this before
  setup. Do not silently fork, switch agents, close the user's session or try
  to reopen it from another writer. Ask whether to resume that saved thread
  in the shared CLI after the user releases it, or use a new test thread.
- For **another agent**, always choose a new private text channel and a
  different thread. Check that no other machine runs that route and no
  unrelated integration relays the chat. Leave Claude and its bot alone.

### Choose the sender

- **Dedicated (default):** create a bot whose displayed name matches the
  conversation, or select a bot already dedicated to it. No sharing flag.
  A server nickname can override the bot name. Check the actual sender on the
  test message before pairing. Do not rename a bot used elsewhere.
- **Shared (opt-in):** the same Discord sender appears across channels on
  this server. Ask before sharing that identity and its permissions. Each
  bridge connects independently and filters for one channel. Use
  `--share-bot` on **both probe and run for every participating route**.
  Sharing never enables remote approvals or relaxes channel privacy.
- A dedicated bridge blocks local reuse. On a conflict, leave the running
  bridge alone. Offer another bot or ask permission to restart the original
  route with sharing enabled. Never reset its token to pair a second channel.
  Local locks and login spacing only cover the same OS account and computer.
  On different machines coordinate assignments manually and stagger starts
  by at least six seconds per bot. See [Discord Gateway limits](https://docs.discord.com/developers/events/gateway#rate-limiting).

## 2. Prepare the runtime on the agent's computer

Run from the trusted **plugin root** containing `bridge/__main__.py` (two
levels above this skill directory), not the project being shared. Resolve the
installed path for the operator. Use this directory in each terminal.

First check the local CLI with `codex app-server --help` and `codex --help`.
Confirm sign-in, `--ws-auth`, `--ws-token-sha256`, `--remote` and
`--remote-auth-token-env`. Stop if the local CLI lacks these options.

Follow the host's runtime instructions. Use its workspace dependency resolver
when available (for example `codex_app.load_workspace_dependencies`), and
select the Python executable for **this machine**. If no interpreter is
provided, check the host's approved Python launcher (such as `py -3` on
Windows or `python3` on macOS). If none is permitted or available, stop and
report the missing prerequisite. Never guess a fixed executable path.

The commands below are templates. Substitute the actual interpreter and paths,
quoting them for the current shell. In PowerShell use `& "path to executable"`.
Verify the version and absolute path before installing anything:

```sh
HOST_PYTHON -I -c "import sys; print(sys.executable, sys.version); sys.exit(sys.version_info < (3, 11))"
```

Use Python 3.11+ (3.12 or 3.13 recommended). Compare the versions below
with `bridge/requirements.txt`. If both match, use that interpreter directly
as `BRIDGE_PYTHON`.

```sh
HOST_PYTHON -B -c "import discord, websockets; print(discord.__version__, websockets.__version__)"
```

If a dependency is missing or incompatible,
with authorization, create a dedicated environment outside the project and
plugin cache, for example in the user's home at `.venvs/codex-discord`. Skip
creation if it already works. Do not install into the host's managed runtime.

```sh
HOST_PYTHON -I -m venv "ENV_DIR"
BRIDGE_PYTHON -I -m pip install -r bridge/requirements.txt
```

For a private environment, `BRIDGE_PYTHON` is the absolute path to
`ENV_DIR/Scripts/python.exe` on Windows or `ENV_DIR/bin/python` on macOS.
Use that same executable in **all** commands. Never rely on shell activation.
If the host forbids virtual environments, use its prescribed dependency method
or stop. Confirm the required imports and entry point before pairing:

```sh
BRIDGE_PYTHON -B -m bridge --help
```

Get approval before changing permissions, starting live sharing or sending
test messages. Replace `PROJECT_PATH` with the intended absolute project
directory, including for credential setup.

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

For a remembered bot on this account, skip token setup. Probe the **new**
channel with the same bot ID and without `--remember`. Append `--share-bot`
when sharing. If the token is missing, have the operator retrieve it from
their password manager; do not regenerate it to add a channel.

Discord needs the token to connect and authorize messages, including after a
restart. On the bot's **Bot** page, use **Reset Token** only when a new token
is needed. It invalidates the previous one. Keep the token in your password
manager. [Discord's bot setup](https://docs.discord.com/developers/quick-start/getting-started)
explains why you can't display it again later.

**Ask once:** “Remember this bot on this computer? This stores a plain-text
copy under your user account so you won't have to enter it again.” Explain
the single visible test message and get permission. With consent, prepare
this command with real paths and numeric IDs for the operator to run in an
interactive local terminal. The operator pastes the token only at the hidden
prompt. Never request it in chat, include it in a command or inspect the file.

```sh
BRIDGE_PYTHON -B -m bridge probe --remember --project "PROJECT_PATH" --bot BOT_ID --guild SERVER_ID --channel CHANNEL_ID
```

The probe checks the bot and channel, sends one labeled message and confirms
its Gateway receipt. It does not attach Codex. It can test a public channel;
live sharing requires a private one. Confirm the displayed sender name,
bot ID and channel. Review warnings about other visible channels and servers.
Other intentionally paired channels are expected for a shared bot.

- Only a successful probe with `--remember` saves a new token. The file is
  `.codex-discord-bridge/bot-BOT_ID.key` under the operator's home. Existing
  files are reused automatically by `probe` and `run`, never overwritten.
  No password manager or Keychain lookup is required.
- On macOS the directory and file use 0700 and 0600. On Windows check that
  the directory inherits access only for the operator and trusted system
  administrators. Use a local, non-synced profile. Processes running as this
  user may read the file. Use a separate account if that is unacceptable.
- For an existing single-line file on a private disk, supply
  `--token-file "ABSOLUTE_PATH"` to both commands instead of `--remember`.
  Keep it outside the checkout and project. For memory-only use with no
  stored token, omit both flags; skip the optional probe to enter it only
  once per live launch.
- To rotate, stop sharing, generate the replacement in Discord, update your
  password manager and move the exact old bot file out of the way before
  repeating the verified setup. Never reuse a test credential for deployment.

## 6. Share a session

Use three terminals in the plugin root. The server should run as the
normal lab user, in a trusted checkout. No inbound network ports need opening.

1. Start one authenticated loopback server: `BRIDGE_PYTHON -B -m bridge serve`.
2. Start the normal terminal UI against that server:
   `BRIDGE_PYTHON -B -m bridge local --project "PROJECT_PATH"`. To resume a saved chat,
   add `--thread THREAD_UUID`. Close any independent writer first. For a new
   chat send a first message locally, then use `/status` to find the session ID.
3. Start sharing only after verifying the active chat and working directory:

```sh
BRIDGE_PYTHON -B -m bridge run --project "PROJECT_PATH" --thread THREAD_UUID --bot BOT_ID --guild SERVER_ID --channel CHANNEL_ID --user OWNER_ID
```

For a shared identity, append `--share-bot` to the run command too. For an
additional conversation on the same machine, use an existing trusted server
with the intended thread loaded, or choose a free port for a separate server.
Do not stop another server or remove its live key.

Start with local-only decisions. Only add `--approvals` to `run` after explicit consent to remote command decisions. Sharing still forwards new text to
Codex and mirrors prompts. To change port, pass the same `--port` to all three
commands. The default is 46137. The server key is temporary and separate from
the bot token. If a crash leaves `server-PORT.key` behind, check that no server
still owns that port before removing that one stale key or use a new port.

On macOS, `run --unix-socket /absolute/private/socket` can instead join a known,
trusted Codex app-server Unix socket. No automatic discovery, takeover or
secondary server reading a shared history file. An arbitrary chat already
open in the desktop GUI or a standalone CLI may have no accessible listener.
Do not assume a shared connection just because the thread appears in a picker.
Closing the terminal UI alone does not stop sharing. Stop **run** with Ctrl+C
first, then close the local UI and server.

## 7. Verify the route

Wait for “Sharing thread” with the intended thread, channel and user IDs.
Choose a new word **only in the local chat** and ask Codex to remember it.
From the owner's Discord account ask for the word, without mentioning the bot.
Check that the local conversation receives the message and Discord receives
one answer. Ask a follow-up to confirm continuity. Do not use sensitive data.
The probe alone cannot prove this. For an authorized approval test use a
harmless request, confirm the identical prompt locally, and decline it. Check
that the buttons disappear. No local prompt means no approval test occurred.

If the bot is online but silent, check ownership, Message Content Intent,
the exact channel and whether `run` is still active. If it can't see the server,
verify **Guild Install** included the bot. For denied channel access check
member overrides, not the token. “Already has an active writer” means the
wrong server owns the chat. To disconnect just one conversation, stop that
route's `run` process and remove only that channel's access if requested.
Removing the bot from the server, deleting the saved credential or rotating
the token affects other routes using the same identity.

## What gets through

- New plain messages from the configured owner start a turn, or steer the
  specific active turn. No mention needed. No DMs, threads, webhooks, bots,
  attachment handling, history replay, edit replay or chat commands.
- New local user text and completed assistant replies mirror automatically.
  No intermediate commentary, tool logs or history import. Long messages split.
  Mention notifications are disabled. A basic secret filter is best effort;
  only use a chat whose contents, command details and paths may go to Discord.
- Permission prompts appear in both places. With `--approvals`, eligible
  local commands have **Approve once** and either **Decline** or **Reject and
  stop turn**, according to Codex. Buttons are tied to the pending request,
  message, channel and owner and expire after five minutes. The server's
  resolution retires the controls. No persistent grants, shell rule changes or
  interpretation of chat text as approval. Review file changes, requests for
  added permissions, hidden commands and unsupported decisions locally.
- Normal conversation can still prompt work within Codex's existing permissions.
  Do not attach this trial to hardware control. It does not repair Windows
  sandbox issues or give a master agent authority over a worker.
- The bridge records inbound message IDs in SQLite before submitting. On an
  ambiguous failure check the local session before resending. The bridge stops
  on connection loss or overflow. Restart manually; disconnected messages are
  not backfilled. Stale buttons cannot authorize anything in a new process.
