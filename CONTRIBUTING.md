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
CI runs it on macOS, Windows and Linux, checks the packaged launcher
on Windows and runs both Ruff checks. Set `BRIDGE_TEST_INSTALL=1` to include the CI packaging test:
it builds, reuses and repairs disposable virtual environments using pip.
Supply a local wheelhouse with `PIP_FIND_LINKS` and `PIP_NO_INDEX=1` for
offline testing. Native installer tests substitute a temporary Codex CLI.

For the optional integration suite, set `BRIDGE_TEST_CODEX` to the absolute
path of a native Codex executable and repeat the unittest command. It needs
local socket access. The tests use disposable projects and local app servers
with simulated model and Discord traffic. Set `BRIDGE_TEST_DESKTOP_RUNTIME`
to the installed `codex-discord-runtime` executable to exercise that entry
point in the Unix or Windows relay test. The relay tests substitute a pipe
client for the Desktop GUI. The sandbox test runs harmless commands in both supported
modes, against disposable local listeners and stand-in storage. Run from a
checkout outside writable temporary roots so the stand-ins are not writable
by the test thread.

The [Codex protocol workflow](.github/workflows/protocol.yml) runs the
integration suite on all three platforms on manual dispatch. Choose an
exact published CLI version with native npm packages for each platform.
It installs the packaged relay and needs no Discord or model credentials.
Use it when evaluating a new CLI. It cannot verify Desktop's runtime
override or replace the manual Store launch check.

On Windows the test uses a fresh, unelevated profile. It reports whether
the sandbox can read a disposable marker, reach an inert listener or write
to sibling directories. A project write must work only in workspace-write
mode. If Windows allows loopback, the marker must be unreadable and the
test server must reject anonymous connections. Unix still requires blocked
TCP and Unix socket connections. No real state files are inspected.

When preparing a release, keep the plugin manifest, launcher metadata and
Codex client version in sync. Install from the intended marketplace and
follow the [pairing guide](plugins/codex-discord/skills/discord/references/bridge.md)
on each target platform. Verify message delivery and both approval surfaces
using a disposable project. Record the results in the [approval coverage table](docs/approval-coverage.md).
Check that changing permission modes in each
actual UI stops sharing. On Windows verify a Store launch after an update.
Keep credentials, local state and personal
identifiers outside the checkout.

## Launcher artwork

Keep the [three icon files](plugins/codex-discord/bridge/icons) in sync.
The plugin uses the 512 px PNG. Finder uses the ICNS (16–512 pt at 1× and
2×), and the Windows Start menu uses the ICO (16, 20, 24, 32, 40, 48, 64,
128 and 256 px). Export these before packaging; setup needs no image tools.

<details>
<summary>Original artwork prompt (built-in image generation, transparent background)</summary>

Use case: logo-brand. Create one square desktop launcher icon merging OpenAI Codex and Discord, on a genuinely transparent background. A saturated Discord blurple to indigo rounded-square tile, subtle satin depth. Center a bold white Discord controller silhouette whose two eye cutouts form the Codex terminal prompt `>_`, a chunky right chevron and thick low underscore, with rounded tips. Keep the distinctive twin ears and curved Discord smile edge. One unified symbol, optically centered, straight-on, high contrast, readable at 16 px. Tile fills 88% of the square; transparent outer margins. No words, extra marks, mockups or shadow outside the tile.

</details>
