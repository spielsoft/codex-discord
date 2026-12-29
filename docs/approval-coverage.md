# Remote decision coverage

This is the local 0.11.0 development build. **Live Discord and macOS verification are outstanding for every row.** Do a dry run in a disposable project with no hardware attached before using remote controls in an experiment.

The inventory comes from `codex app-server generate-json-schema --experimental` on Windows with CLI 0.178.0 and 0.179.0-alpha.5.1. Both exported the same ten methods in `ServerRequest.json`. The [Codex app-server guide](https://developers.openai.com/codex/app-server/) describes the protocol. Recheck the installed build before assuming a new request or decision is equivalent.

## Verification by method

The table describes `run --all-approvals`. With neither approval flag, decisions stay local. The narrower `--approvals` mode only enables one-time local command decisions. Enabling a route does not change the app-server sandbox or approval settings.

**Windows server** means an isolated native Windows app-server with simulated model and Discord traffic. **Fixture** means automated tests with synthetic requests or interactions. **Schema** means inventory only. A server result covers only the action named.

| Server request or variant | Discord behavior | Verification |
| --- | --- | --- |
| `item/commandExecution/requestApproval` · command | Show the complete request. Offer allowed one-time responses, distinguishing decline from cancelling the turn. Require confirmation for remote environments. | Windows server, including a one-time approval for a harmless echo command, a simulated Discord button and a decision from a second client. Fixtures for long inputs and remote environments. |
| Same · `humanCommand` | Fresh one-time checkpoint decision for this callback. | Fixture |
| Same · `writeStdin` | Show the terminal item, callback ID and exact escaped input. Decide only this submission. | Fixture |
| Same · network or additional permissions | Review the host, protocol and requested privileges. Confirm extra permissions. | Fixture |
| Same · session and policy amendments | Confirm an explicit session grant or an exact offered command or host policy. No rule is inferred from a suggestion alone. | Windows server offered a command rule. Rule changes and session decisions tested with fixtures only. |
| `item/fileChange/requestApproval` | Review the correlated file paths and diffs. Approve once or for the session, decline or cancel. A requested root needs separate confirmation. A changed patch invalidates the previous review. | Windows server, verified the file stayed absent after decline and had the expected contents after approval in a separate test. Fixtures for changed and recovered patches. |
| `item/permissions/requestApproval` | Deny, or confirm requested permissions for the turn or session. Turn grants can request strict review. Offer supported subsets without dropping deny rules. | Windows server, verified an empty grant after network denial and exactly one read path with turn scope and strict review after approval. Fixtures for subsets. |
| `item/tool/requestUserInput` | Choose by label or enter nonsecret text where allowed. Review answers before sending. Nonblocking questions allow steering. | Windows server, verified the exact selected answer at the model boundary. Fixtures for paged menus and free text. |
| `mcpServer/elicitation/request` · `form`, `openai/form`, `openaiForm` | Fill a supported typed form, decline or cancel. Standalone requests survive unrelated turn completion. | Windows server, a local MCP tool received a typed integer in form mode. Fixtures for OpenAI variants and standalone requests. |
| Same · `url` | Acknowledge a bare HTTPS origin after opening it externally. For other links, withhold the URL and offer decline or cancel. | Windows server, the MCP tool received a decline without visiting the URL. Fixtures for screened links. |
| Same · `openai/userVerification` | Decline or cancel. Complete verification on a trusted device to accept. | Fixture |
| `execCommandApproval` | Show exact arguments and working directory. Use the legacy decision format for the attached conversation and active turn. | Fixture |
| `applyPatchApproval` | Review the supplied changes and any root grant. Use the legacy decision format. | Fixture |
| `item/tool/call` | The registered tool client executes the call. The bridge does not impersonate it. | Schema |
| `account/chatgptAuthTokens/refresh` | Authentication stays with the account client. | Schema |
| `attestation/generate` | Attestation stays with the trusted client. | Schema |

## Protocol boundaries

Codex decides which requests reach the attached client and which answers are valid. A question has an answer map and no generic decline action. A device proof cannot be replaced by a Discord button. The file approval packet omits the diff, so the bridge needs the matching file item or an item lookup. Codex labels the effect of `grantRoot` unstable. Treat it as a possible session-wide write grant. A session grant or saved rule may affect later work even after this route stops.

## Bridge limits and recovery

- The bridge withholds potential credentials, secret questions, authentication links and incomplete reviews. Screening is best effort. Discord receives any text you type into it, including rejected input.
- Reviews use escaped JSON. Read every numbered part bearing the same review ID. Indexes on policy and permission buttons are zero-based. Review the complete option before using a shortened menu label.
- File grants require inspectable local paths outside private bridge storage and the socket directory. When Codex mirrors paths in legacy lists and current entries, the bridge checks that the two agree. Conflicting representations, special paths and glob grants are unsupported. Choose all, network only, files only or a safe single entry when offered. Above 64 entries the bridge offers group choices only. It cannot compose arbitrary subsets.
- Forms support flat strings, enums, numbers, integers, booleans and enumerated string arrays. Supply arrays as JSON. Unsupported constraints, sensitive fields and complex schemas require local review. The bridge limits each text field to 4,000 characters and pages options in groups of 25 using [Discord components](https://docs.discord.com/developers/components/reference).
- After five minutes the owner can send `!pending` in the paired channel for fresh controls on unanswered requests. This discards unfinished form inputs. During a disconnect the old controls cannot send decisions. A fresh attachment only restores approvals Codex reissues for the same loaded thread. A submitted decision is never automatically replayed. Check the local client if delivery is uncertain.
- A lost connection can leave an instrument running. Follow the [experiment safeguards](../SECURITY.md#supervised-experiments) independently of the bridge.

## Release checks

Run the [integration suite](../CONTRIBUTING.md) on each target platform. With an explicitly authorized private test channel, exercise each applicable row using harmless requests. Confirm both directions of resolution, concurrent prompts, channel and owner isolation, expiry, refresh and reconnect. Record the CLI, Desktop and plugin versions and the actual outcome. Keep credentials and raw request contents out of reports. A simulated model, synthetic button callback or successful pairing alone cannot establish live Discord coverage.
