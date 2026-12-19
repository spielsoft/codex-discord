# Codex Discord

Connect one live Codex conversation to one private Discord text channel.
The bot mirrors local messages, final answers and permission prompts.
Only the bot application's owner can send input. Intermediate progress and
old messages stay out of Discord. Approval buttons are opt-in.

Use a dedicated bot named for each conversation by default. To share one
sender across conversations, use `--share-bot` on every participating
`probe` and `run`. Each conversation still needs a different private channel.

## Install

Use Codex with plugin support and a signed-in CLI on the agent's computer.
The two clients must use the same Codex app server. **An open desktop chat
alone is not enough.** The [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md)
starts with this check, then covers Python, bot creation, inviting the bot
to an existing server, private-channel access and verification.

From the repository root, register the local marketplace once:

```sh
codex plugin marketplace add .
```

If already registered, verify that `codex plugin marketplace list` points
to this checkout. Install or refresh from the registered source:

```sh
codex plugin add codex-discord@codex-discord
codex plugin list
```

Restart Codex and start a new conversation. Confirm Codex Discord 0.6.0
(or its stamped build) is enabled and contains `bridge/__main__.py`.
A GitHub install sees only published files. Do not mix a GitHub marketplace
and a local marketplace with the same name.

Ask **$discord to check whether this conversation can connect, then help
me set up a private Discord channel for this agent.** Installation does not
start a listener or grant approval rights. To stop sharing, stop the bridge's
`run` process, not just the chat UI.

See [test evidence and limits](docs/bridge.md), [security](SECURITY.md)
and [development](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
