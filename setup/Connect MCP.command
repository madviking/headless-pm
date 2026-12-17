#!/bin/bash

setup_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)" || exit 1
repo_dir="$(dirname "$setup_dir")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH:/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS"

for name in .venv venv claude_venv; do
    python="$repo_dir/$name/bin/python"
    if [[ -x "$python" ]]; then
        exec "$python" "$setup_dir/connect_mcp.py" "$@"
    fi
done

printf '%s\n' "No repository virtual environment found. Run ./setup/universal_setup.sh from the repository root, then try again." >&2
exit 1
