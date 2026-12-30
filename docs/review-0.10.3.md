# Open checks from the 0.10.3 review

The Linux review used Codex CLI 0.180.0. The full suite passed 129 tests
and skipped two Windows-only checks for process ownership and shortcut
creation. Tests exercised the native Linux CLI and both Desktop relay
transports with a simulated GUI, model and Discord connection.

## macOS CLI daemon

On Linux, Codex CLI 0.180.0 reported `daemon_auto_start` enabled. The
installed bridge found the current thread on the daemon's private Unix
socket without an explicit `app-server --listen` or `codex --remote` launch.
The earlier Mac setup may reflect the CLI version or launch configuration.
We have yet to verify ordinary startup on macOS.

- [ ] Record the macOS version, `codex --version` and the output of
  `codex features list | grep daemon`. Leave existing settings unchanged.
- [ ] In a disposable project, start a new chat with plain `codex` and send
  a first message. From that conversation, run the verified bridge's
  `check` command without flags, following the
  [pairing guide](../plugins/codex-discord/skills/discord/references/bridge.md#confirm-the-running-thread-before-setting-up-discord).
  If the sandbox hides the socket, retry with approval outside the sandbox.
  No Discord token or live pairing is needed for discovery.
- [ ] Record whether `check` confirms that exact thread in `thread/loaded/list`
  and what kind of endpoint it found. Omit identifiers and socket paths.
  If confirmed, recommend ordinary startup first in the macOS CLI instructions
  and keep `serve` and `local` as a fallback. A successful CLI check alone
  leaves the Desktop launcher question open.

## Native Desktop

Use a disposable project and the [pairing guide](../plugins/codex-discord/skills/discord/references/bridge.md).
Record the OS, app and bundled runtime versions for each result.

- [ ] **Windows**. Investigate intermittent shared launches. Verify the
  launcher distinguishes the GUI from a same-named CLI, detects a running
  copy in the current account and finds the bundled runtime after a Store
  update. Confirm the adapter passes helper commands through unchanged.
  The review fixed one parsing error but did not establish the cause of
  the reported startup problem.
- [ ] **macOS**. Repeat the shared launch from Finder. Verify the bridge
  finds the intended thread through the protected socket and that a normal
  launch after quitting no longer uses the adapter.
- [ ] **Both platforms**. Confirm that messages and replies appear once
  in the open GUI without reopening the thread. With one-time approvals
  explicitly enabled, decline a harmless request from each client in turn
  and confirm the other prompt retires. Verify an incompatible permission
  change stops sharing.

## Live Discord

- [ ] In a private test channel, exercise local input, owner input, steering,
  and one-time buttons. Verify a brief Gateway interruption suspends
  delivery and recovery does not duplicate input.
- [ ] Change channel access during a disconnect and verify the bridge stops
  before releasing queued messages. If an individual Discord server becomes
  unavailable, confirm only its routes stop and require fresh verification.

## Unexplained terminal input

Unexpected text appeared at a shell prompt while two Codex sessions were
open in tmux. A later check found separate foreground CLI processes and
a third pane running Bash. Pane synchronization was off at inspection time.
The source of the text remains unknown. The review found no evidence
linking it to the bridge.

- [ ] If this recurs, leave the input unexecuted. Record the time, active
  pane, foreground process group and synchronization state without capturing
  command or chat content. Attempt reproduction only in disposable panes
  with synthetic text.
