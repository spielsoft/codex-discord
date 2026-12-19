# One Discord channel, one live Codex thread

Run the bridge on each agent's computer. Use a private regular text channel
per agent. Prefer a matching bot name, or explicitly share a sender across
channels with `--share-bot`. The Discord account that owns the bot is the only
supported operator. Use a disposable project first.

## Start here

Follow [the complete setup guide](../plugins/codex-discord/skills/discord/references/bridge.md)
for the existing-server invitation, private channel permissions, token,
session and round-trip checks. From a checkout, run its commands at the
repository root. The plugin contains the implementation; the repository's
`bridge/` entry point loads that same code.

## Verification

```sh
python -B -m unittest discover -s bridge/tests -v
```

To include the two optional integration tests, set `BRIDGE_TEST_CODEX` to an
absolute Codex **binary** path for the test process. They run temporary local
servers, simulated model responses and synthetic Discord events, and reject
all actual command requests. No Discord credentials needed. The portable suite
is configured for Windows and macOS CI. Before live use, verify on the target
machine that a local message and Discord reply appear once on each side, that
both clients see the same test prompt, and that declining on either side
disables the other prompt. Test with harmless commands only.

### Live acceptance check on macOS

Two messages sent through a signed-in Discord browser reached the same running
Codex conversation. The first response recalled a word introduced only in
the local chat. The second reused the word and returned the result of a new
calculation. The local client matched the two Discord message IDs, and the
browser showed both replies.

A separate disposable Codex server used scripted model responses to request
an innocuous echo command. A human clicked **Approve once** in Discord, a
local client rejected a second request, and the browser clicked **Reject and
stop turn** on a third. All three cards retired. Codex reported the third turn
as interrupted.

The test channel was visible to the server's default role. The one-off harness
accepted only predetermined owner messages and restricted the conversation's
outgoing text to expected test answers. This did not test unrestricted live
sharing, production private-channel setup, GUI attachment or Windows. Keep the
private-channel check enabled for normal use.

Protocol references: [Codex app server](https://developers.openai.com/codex/app-server/),
[Discord Gateway](https://docs.discord.com/developers/events/gateway) and
[Discord interactions](https://docs.discord.com/developers/interactions/receiving-and-responding).
