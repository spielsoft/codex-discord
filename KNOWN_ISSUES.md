On Windows with CLI 0.178.0 and 0.179.0-alpha.5.1, both unelevated sandbox modes reached an inert loopback listener with networking disabled. Both denied private marker reads and sibling writes, and the test server rejected anonymous clients. Protect local state from [shared launch](SECURITY.md#local-trust-boundary) onward, even before Discord pairing.

On Windows with CLI 0.179.0 and bridge 0.11.0, `codex-discord check` in an existing CLI session using `unix://` reports “The Windows bridge cannot join a private Unix socket.” Investigate attaching in place only if Codex exposes an authenticated endpoint that can verify the same live thread without starting a second writer.

With the GitHub marketplace still registered, the cached Discord skill reverted to 0.10.2 after a one-time local 0.11.0 install on Windows. Its installer rejects the healthy 0.11.0 runtime. Run `setup_bridge.py --check` from the matching checkout with the private Python before attempting repair.
