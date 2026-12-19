# Development

Use a dedicated Conda environment for development. From the repository root:

```sh
conda create -n codex-discord python=3.12 pip
conda activate codex-discord
python -m pip install -r bridge/requirements.txt
python -B -m unittest discover -s bridge/tests -v
git diff --check
```

The only implementation is in `plugins/codex-discord/bridge`. The root
`bridge` package loads that implementation for development. Keep the
[installed guide](plugins/codex-discord/skills/discord/references/bridge.md)
independent of your development environment. Never commit credentials,
local state, private sessions, identifiers, or dependency environments.

Before release, check [the integration tests](docs/bridge.md), validate the
skill and manifests, install from the intended marketplace, and confirm the
version and files in a new chat. Test private-channel pairing and both
decision surfaces on macOS and Windows before claiming platform support.
Do not use a real project or hardware for an approval test.
