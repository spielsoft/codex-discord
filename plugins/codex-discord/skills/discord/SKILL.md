---
name: discord
description: Connect one live Codex conversation to a private Discord text channel using a dedicated or shared bot. Use to set up, verify, troubleshoot, or stop the two-way bridge and its optional owner-only decision controls.
---

# Discord

Follow [the pairing guide](references/bridge.md). Guide the operator through
manual steps and continue authorized work without asking again.
Resolve the plugin root from this skill's directory, two levels up.
Verify that `setup_bridge.py`, `bridge/__main__.py` and the pairing guide exist there.

For a status or disconnect request, use the verified thread and server
endpoint. If unknown, run the discovery check below. Use `status` to inspect
the pairing. To disconnect, target only the requested thread with
`stop --thread THREAD_UUID` and verify with `status` on the same endpoint.
Do not terminate the manager, remove credentials or change Discord access.
No bot setup or probe is needed for these operations.

Get permission before installing dependencies or changing Discord settings.
Never alter Codex's sandbox settings or treat Discord text as an approval.
Keep decisions local unless the owner explicitly selects `--approvals` for
eligible one-time commands or `--all-approvals` for broader decisions.
Explain session grants and persistent rules before enabling the latter.
Never infer broader consent from an existing pairing or command approval.
Keep credentials and device verification local. The owner can send
`!pending` in either remote mode to refresh expired controls without
resending a decision.

Test with disposable inputs and no hardware. For supervised experiments,
confirm a plan for lost communications, independent interlocks and a local
emergency stop. Disconnecting a route can leave work running.

1. Identify the intended computer, project and active conversation. Keep
   the conversation open. Do not choose a server based on the UI or chat history.
   Confirm that the conversation uses read-only or workspace-write mode,
   network access disabled and approvals enabled. Stop on incompatible settings.
2. Use the guide's preflight and verified private bridge command from
   `~/.codex-discord/runtime.json`. Reuse the installation across conversations.
   For installation or repair, follow host policy and prefer Codex's Python
   over the user's default. Install packages only in the private environment.
3. Run `bridge check` from the intended conversation before bot setup.
   Let it discover the server. Use the returned thread and endpoint for
   all later commands. For a private connection, missing thread or unverified
   endpoint, stop and explain the specific result. For ordinary Desktop
   stdio, offer the guide's optional one-launch adapter before a CLI handoff.
   It requires a full app restart by the user, never by the agent. Check
   active work in other chats first. Don't change global settings or use
   the adapter on top of another override. Verify again after launch.
   Check `bridge status` on the verified endpoint. If this exact pairing
   is live, report it and stop. For a suspended route, check status again
   after Discord reconnects; do not create a second pairing.
   For another thread, `run` registers it and exits. Never restart a server
   to add a thread.
4. Default to a dedicated, personally owned bot named for this conversation.
   Only share an identity on explicit request. Use a different private channel
   for every conversation. Follow the guide's `--share-bot` instructions for
   reuse; never stop, rename, reset or change access for another connection.
   Reuse a verified saved token. For a new bot, offer `--remember` and explain
   private plain-text storage. The operator enters the token locally, never
   in chat or an agent-controlled terminal.
5. For live pairing, name the conversation, bot, server and private channel.
   Ask once to send one verification message and, if it succeeds, start
   two-way sharing there. If the operator already authorized both for that
   pairing, proceed. Test-only permission ends at the probe.
6. After a successful matching probe, **continue directly to `run` and
   `status` without a second confirmation** when both steps are authorized.
   Pause on failed or uncertain verification, a mismatch or unexpected
   permissions. Never infer consent to share from probe success alone.
7. Verify the exact route is live, then check both directions with the
   operator. Report the bridge PID, thread, channel, machine, remote
   decision mode and `stop --thread` command.
   Leave the first manager terminal running while other routes depend on it.
   Distinguish installed, probed, and live. Never imply an unattended listener
   exists just because the plugin is installed.
