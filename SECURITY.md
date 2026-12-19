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
Keep the bot token, server keys and state outside the project and restrict
filesystem access. A process running under the same account may read them.

Remote buttons are optional, one-time and bound to the owner and pending
request. Review unsupported decisions locally. Stop the bridge immediately
if access is in doubt. Revoke Discord access, rotate the token and review
both clients for unexpected actions. See the [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md).

Report suspected vulnerabilities privately to spielman@spielsoft.com.
Use a synthetic reproduction. Never include live identifiers, credentials,
chat logs or screenshots containing private data.
