# macOS follow-up

When working on this repository on macOS, read the
[CLI daemon investigation](docs/review-0.10.3.md#macos-cli-daemon) first.
Linux Codex CLI 0.180.0 already hosted the conversation on a shared daemon.
Check whether ordinary `codex` startup on the Mac also lets the bridge find
the live thread without `serve` and `local`. Record the result in the review
notes. Evaluate Desktop separately because the GUI can use a private server.
