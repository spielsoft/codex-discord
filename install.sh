#!/bin/sh
# POSIX bootstrap: also works when the script arrives on stdin.
set -eu

install_bridge() {
    source_url=https://github.com/SpielSoft/codex-discord.git
    if [ "${1:-}" = --local ]; then
        source_url=$(CDPATH='' cd -- "${2:?Pass the marketplace root after --local}" && pwd -P)
        shift 2
    fi
    bundled_cli=Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex
    codex_bin=${CODEX_DISCORD_CODEX:-}
    if [ -z "$codex_bin" ]; then
        # A custom app may be the only installation. Leave setup's flags intact.
        previous=''
        for arg do
            case "$previous:$arg" in
                --app:/*) bundle=$arg ;;
                *:--app=/*) bundle=${arg#--app=} ;;
                *) previous=$arg; continue ;;
            esac
            if [ -x "$bundle/$bundled_cli" ]; then codex_bin=$bundle/$bundled_cli; fi
            break
        done
        codex_bin=${codex_bin:-$(command -v codex || true)}
    fi
    if [ -z "$codex_bin" ]; then
        for bundle in /Applications/ChatGPT.app "$HOME/Applications/ChatGPT.app"; do
            if [ -x "$bundle/$bundled_cli" ]; then codex_bin=$bundle/$bundled_cli; break; fi
        done
    fi
    if [ ! -x "$codex_bin" ]; then
        echo "Cannot find Codex. Set CODEX_DISCORD_CODEX to the absolute CLI path." >&2
        return 1
    fi

    py=''
    runtime=${XDG_CACHE_HOME:-$HOME/.cache}/codex-runtimes/codex-primary-runtime/dependencies/python/bin
    for candidate in "${CODEX_DISCORD_PYTHON:-}" "$runtime/python3" "$runtime/python" \
        python python3; do
        [ -n "$candidate" ] || continue
        if "$candidate" -I -B -c 'import ensurepip, sys, venv; sys.exit(sys.version_info < (3, 11))' </dev/null 2>/dev/null; then
            py=$candidate
            break
        fi
    done
    if [ -z "$py" ]; then
        echo "No Python 3.11+ with venv and ensurepip. Open Desktop to provision its runtime, or select a compatible Python with CODEX_DISCORD_PYTHON." >&2
        return 1
    fi

    # Only execute the setup helper from the requested Codex marketplace.
    root=$("$py" -I -B -c '
import json, os, subprocess, sys
cli, source = sys.argv[1:]
error = "Codex plugin command failed. Check Codex version and marketplace settings."
def plugin(*args):
    try:
        result = json.loads(subprocess.check_output([cli, "plugin", *args, "--json"]))
    except (ValueError, OSError, subprocess.CalledProcessError):
        sys.exit(error)
    if not isinstance(result, dict):
        sys.exit(error)
    return result
# Codex itself rejects a marketplace registered to a different source.
market = plugin("marketplace", "add", source)
if market.get("marketplaceName") != "codex-discord":
    sys.exit(error)
result = plugin("add", "codex-discord@codex-discord")
path = result.get("installedPath")
if result.get("pluginId") != "codex-discord@codex-discord" or not isinstance(path, str) or not os.path.isabs(path):
    sys.exit(error)
print(path)
' "$codex_bin" "$source_url")
    if [ ! -f "$root/setup_bridge.py" ]; then
        echo "Missing installer. Upgrade the codex-discord marketplace and try again." >&2
        return 1
    fi
    "$py" -I -B "$root/setup_bridge.py" --codex "$codex_bin" "$@" </dev/null
}

install_bridge "$@"
