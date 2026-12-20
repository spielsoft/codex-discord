# Codex Discord

In the conversation you want to share, ask `$discord` to check the active
session and guide you through pairing a private Discord text channel.

Use the [native installer](https://github.com/SpielSoft/codex-discord#quickstart)
once per OS account to prepare the private environment and optional Desktop
shortcut. The [pairing guide](skills/discord/references/bridge.md) covers
server discovery, Desktop and CLI startup, bot permissions, credentials,
and verification. Installation alone does not start a listener.

The Discord application owner can send text to the paired conversation.
Local messages, final replies and approval prompts mirror automatically.
Command decisions stay local by default. Each conversation needs a distinct
private channel. Choose a dedicated bot for a distinct name or explicitly
enable sharing on every route using the same bot.

Keep the first bridge process running. Ask `$discord` to show active routes
or stop sharing just this chat. Closing the manager stops every route on
the same Codex server.
