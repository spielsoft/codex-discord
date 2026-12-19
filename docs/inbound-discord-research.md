# Inbound Discord control research

## Status

Historical proposal. See [the implemented bridge](bridge.md) for current
setup, identity checks, transport behavior and test coverage. The candidate
features below are not an installation or support contract.

## Conclusion

An inbound Discord interface for Codex is feasible, but it should not attempt
to copy Claude Code's private `--channels` protocol. The Discord-facing parts
of Anthropic's plugin are useful references for onboarding, pairing, access
control, and message handling. The Codex-facing implementation should use the
documented Codex app-server protocol.

The `chadingTV/codex-discord` project demonstrates this architecture in a
working standalone service. It maps Discord channels to project directories,
starts or resumes Codex threads, submits turns, streams responses to Discord,
and presents approval requests through Discord controls.

## Why Claude's implementation is not a direct port

Anthropic's Discord plugin runs an MCP server and emits the experimental
`notifications/claude/channel` notification. Claude Code converts that
notification into user input only when it was launched with `--channels`.
That host behavior is Claude-specific rather than a standard MCP facility.

A Codex plugin cannot add an equivalent native CLI flag or make Codex treat an
arbitrary MCP notification as a user message. Copying the Claude MCP server
without replacing this boundary would therefore provide Discord connectivity
but no inbound Codex turn.

## Codex architecture

The Codex app-server is the appropriate control boundary. It supports:

- `thread/start` and `thread/resume` for task identity and continuity;
- `turn/start` for an inbound Discord message;
- streamed turn and agent-message events for replies and progress;
- `turn/interrupt` and turn steering;
- server-initiated approval and user-input requests.

The intended data flow is:

```text
Discord Gateway event
        |
        v
Pairing, allowlist, and activation policy
        |
        v
Discord channel/DM -> project directory and Codex thread mapping
        |
        v
Codex app-server thread and turn calls
        |
        v
Streamed Codex result -> ordinary Discord message
```

This requires a persistent local service. A task-scoped MCP child process is
not sufficient because the service must receive Discord events when no Codex
turn is already active.

## Candidate MVP

The narrow first version should provide:

- bot-based onboarding with a Discord bot token stored only in private local
  configuration;
- short-code DM pairing and a single-user allowlist;
- one regular Discord text channel mapped to one local project directory;
- mention-only activation in shared server channels;
- one persistent Codex thread per Discord channel or DM conversation;
- normal Discord messages in both directions;
- bounded message queuing and a stop action;
- clear completion and failure states;
- approval controls when Codex requires authorization.

DMs, additional channel mappings, attachments, session browsing, richer
status UI, and multi-machine routing can follow after the narrow path is
useful in practice.

## Product integration

The user-facing setup should retain the friendly Slack-inspired style:
Codex opens or guides one focused connection flow, explains the minimum
Discord steps, verifies the connection, and reports the selected destination
without exposing credentials or internal cache paths.

## Security boundaries

Inbound Discord messages can cause an agent to inspect or change local files,
so pairing and allowlisting are mandatory rather than optional convenience
features. The implementation should also:

- ignore unknown users and unselected channels;
- require a mention in shared channels by default;
- bind each Discord destination to an explicit writable project root;
- preserve Codex sandbox and approval policy instead of silently
  auto-approving operations;
- treat Discord content and attachments as untrusted input;
- deduplicate Discord event IDs before starting turns;
- prevent simultaneous clients from steering the same Codex turn without a
  defined queue policy;
- persist only the minimum mapping and recovery state needed for continuity.

## Implementation references and licensing

- [Anthropic Discord plugin](https://github.com/anthropics/claude-plugins-official/tree/main/external_plugins/discord)
  is the reference for pairing, access policy, Discord Gateway behavior, and
  Discord-native interaction design. Its source is Apache 2.0.
- [chadingTV/codex-discord](https://github.com/chadingTV/codex-discord) is the
  reference for connecting Discord to Codex app-server. Its license is labeled
  "MIT License with Attribution Requirement" and requires visible attribution
  for distributed modified versions.
- [OpenAI Codex app-server documentation](https://developers.openai.com/codex/app-server/)
  is the authoritative protocol reference.

Prefer an original implementation against the documented app-server protocol.
If source is copied from either reference, preserve its license, notices, and
attribution separately from this project's MIT-licensed original code.
