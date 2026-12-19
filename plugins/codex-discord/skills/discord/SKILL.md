---
name: discord
description: Connect one live Codex conversation to a private Discord text channel using a dedicated or shared bot. Use to set up, verify, troubleshoot, or stop the two-way bridge and its optional one-time command approvals.
---

# Discord

Follow [the pairing guide](references/bridge.md). Guide the operator one step
at a time. Resolve the plugin root from this skill's directory, two levels up.
Verify that `bridge/__main__.py` and the pairing guide exist there.

1. First identify the intended machine, project, and active conversation.
   Verify that both clients can join the same app server **before** setting up
   Discord. If this chat has no accessible endpoint, explain the CLI handoff
   and ask before moving the conversation or starting a new one.
2. Follow the current host's Python/runtime instructions. Use its dependency
   resolver if available. Never assume an interpreter path, Conda environment
   or shell activation. Use the guide's private runtime and preflight.
3. Default to a dedicated, personally owned bot named for this conversation.
   Only share an identity on explicit request. Use a different private channel
   for every conversation. Follow the guide's `--share-bot` instructions for
   reuse; never stop, rename, reset or change access for another connection.
   Confirm the verified sender name and channel with the operator before
   starting the live route. Offer one-time setup with `probe --remember` and explain
   the private plain-text file. The operator enters the token locally, never
   in chat or an agent-controlled terminal. Reuse a verified saved token on
   subsequent launches without asking for it again.
4. Confirm before dependency installation, Discord changes, a probe message,
   or live sharing. Remote command decisions require separate explicit opt-in.
   Never treat Discord text as an approval or alter Codex's sandbox settings.
5. Verify both directions with the operator. Report which thread, channel and
   machine are paired, whether remote decisions are enabled, and how to stop.
   Distinguish installed, probed, and live. Never imply an unattended listener
   exists just because the plugin is installed.
