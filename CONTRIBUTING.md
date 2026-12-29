# Development

The implementation is in [plugins/codex-discord/bridge](plugins/codex-discord/bridge).
The root `bridge` package exposes the same modules to contributors and tests.
Run the following commands from the repository root in a dedicated environment:

```sh
conda create -n codex-discord python=3.12 pip
conda activate codex-discord
python -m pip install -r bridge/requirements.txt ruff
python -m ruff check bridge plugins/codex-discord
python -m ruff format --check bridge plugins/codex-discord
python -B -m unittest discover -s bridge/tests -v
git diff --check
```

The default suite needs no Discord credentials or Codex installation. It
uses temporary files, pipes and local sockets to test manager registration,
authentication, the Codex protocol and the relay. Allow loopback access.
CI runs it on macOS, Windows and Linux and checks the packaged launcher
on Windows. Set `BRIDGE_TEST_INSTALL=1` to include the CI packaging test:
it builds, reuses and repairs disposable virtual environments using pip.
Supply a local wheelhouse with `PIP_FIND_LINKS` and `PIP_NO_INDEX=1` for
offline testing. Native installer tests substitute a temporary Codex CLI.

For the optional integration suite, set `BRIDGE_TEST_CODEX` to the absolute
path of a native Codex executable and repeat the unittest command. It needs
local socket access. The tests use disposable projects and local app servers
with simulated model and Discord traffic. Set `BRIDGE_TEST_DESKTOP_RUNTIME`
to the installed `codex-discord-runtime` executable to exercise that entry
point in the Unix relay test. The relay tests substitute a pipe client for
the Desktop GUI. The sandbox test runs harmless commands in both supported
modes, against disposable local listeners and stand-in storage. Run from a
checkout outside writable temporary roots so the stand-ins are not writable
by the test thread.
On Linux the suite also opens the native CLI in a pseudoterminal, checks
the project path on the shared server, and verifies that sandboxed commands
cannot access Codex's reserved socket directory.

When preparing a release, keep the plugin manifest, launcher metadata and
Codex client version in sync. Install from the intended marketplace and
follow the [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md)
on each target platform. Verify message delivery and both approval surfaces
using a disposable project. Check that changing permission modes in each
actual UI stops sharing. On Windows verify a Store launch after an update.
Keep credentials, local state and personal identifiers outside the checkout.
Track the [open checks from the 0.10.3 review](docs/review-0.10.3.md)
as you verify each platform.

## Launcher artwork

Keep the [three icon files](plugins/codex-discord/bridge/icons) in sync.
The plugin uses the 512 px PNG. Finder uses the ICNS (16–512 pt at 1× and
2×), and the Windows Start menu uses the ICO (16, 20, 24, 32, 40, 48, 64,
128 and 256 px). Export these before packaging; setup needs no image tools.

<details>
<summary>Original artwork prompt (built-in image generation, transparent background)</summary>

Use case: logo-brand. Create one square desktop launcher icon merging OpenAI Codex and Discord, on a genuinely transparent background. A saturated Discord blurple to indigo rounded-square tile, subtle satin depth. Center a bold white Discord controller silhouette whose two eye cutouts form the Codex terminal prompt `>_`, a chunky right chevron and thick low underscore, with rounded tips. Keep the distinctive twin ears and curved Discord smile edge. One unified symbol, optically centered, straight-on, high contrast, readable at 16 px. Tile fills 88% of the square; transparent outer margins. No words, extra marks, mockups or shadow outside the tile.

</details>
