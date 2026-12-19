# Codex Discord

Ask `$discord` to connect this agent to a private text channel. The
[pairing guide](skills/discord/references/bridge.md) walks through the
session check, runtime, bot invitation, permissions and round trip.

The Python bridge runs on the agent's computer. Installation alone starts
nothing. Use a shared Codex app server and one private channel per agent.
Choose a dedicated bot for a distinct sender name, or explicitly opt each
connection into `--share-bot` to reuse one sender across channels.
Only the bot application's owner can submit text. Local approval decisions
are the default. Stop sharing by stopping the **run** process.
