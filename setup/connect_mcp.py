"""Register the local Headless PM MCP server with user-level client settings."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tomllib


SERVER = "headless-pm"
LAUNCHER = Path(__file__).resolve().with_name("mcp_stdio.py")
REMOVE = {
    "codex": "codex mcp remove headless-pm",
    "claude": "claude mcp remove --scope user headless-pm",
}
LABEL = {"codex": "Codex", "claude": "Claude Code"}


def registration(client):
    """Read only the user-scope entry, without launching any registered servers."""
    home = Path.home()
    if client == "codex":
        path = Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml"
        parse, key = tomllib.loads, "mcp_servers"
    else:
        directory = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home)
        path = directory / ".claude.json"
        parse, key = json.loads, "mcpServers"

    try:
        try:
            config = parse(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if path.is_symlink():
                raise
            return False, None
        servers = config.get(key, {})
        return SERVER in servers, servers.get(SERVER)
    except (OSError, ValueError, AttributeError, TypeError):
        raise RuntimeError(f"Could not read {LABEL[client]} user MCP settings at {path}.") from None


def matching_entry(entry, launcher):
    return (
        isinstance(entry, dict)
        and entry.get("type", "stdio") == "stdio"
        and entry.get("command") == launcher[0]
        and entry.get("args") == launcher[1:]
        and entry.get("enabled", True) is True
    )


def install(client, launcher, dry_run):
    label = LABEL[client]
    exists, entry = registration(client)
    if exists:
        if matching_entry(entry, launcher):
            print(f"{label} already has this Headless PM connection.")
            return
        raise RuntimeError(
            f"{label} already has a different {SERVER} entry. "
            f"To replace it, review it first, then run `{REMOVE[client]}` and retry."
        )

    executable = shutil.which(client)
    if executable is None:
        raise RuntimeError(f"{label} CLI ({client}) is missing from PATH. Install it and retry.")

    add = ["mcp", "add"]
    if client == "claude":
        add.extend(["--scope", "user", "--transport", "stdio"])
    command = [executable, *add, SERVER, "--", *launcher]
    if dry_run:
        print(f"{label} would run {shlex.join(command)}")
        return

    try:
        subprocess.run(
            command,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(
            f"{label} registration could not be confirmed. "
            f"Check the client installation and user settings, then rerun the installer."
        ) from None
    print(f"{label} registered Headless PM. To remove it, run `{REMOVE[client]}`.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", choices=("both", "codex", "claude"), default="both")
    parser.add_argument("--dry-run", action="store_true", help="Preview without changing settings.")
    args = parser.parse_args(argv)

    if not LAUNCHER.is_file():
        parser.exit(1, f"Missing MCP launcher at {LAUNCHER}. Use a complete Headless PM checkout.\n")
    if sys.prefix == sys.base_prefix or importlib.util.find_spec("mcp") is None:
        parser.exit(
            1,
            "Run ./setup/universal_setup.sh from the repository root, then rerun "
            "the installer with the repository virtual environment's Python.\n",
        )

    # Keep the venv interpreter symlink. Resolving it would bypass the environment.
    launcher = [os.path.abspath(sys.executable), str(LAUNCHER)]
    if not args.dry_run:
        try:
            subprocess.run(
                [*launcher, "--check"], check=True, stdin=subprocess.DEVNULL,
                capture_output=True, timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            parser.exit(
                1,
                "The local Headless PM API check failed. Verify the repository's .env "
                "and start the REST API, then rerun the installer. To diagnose the check, "
                f"run {shlex.join([*launcher, '--check'])}.\n",
            )

    clients = ("codex", "claude") if args.client == "both" else (args.client,)
    failed = False
    for client in clients:
        try:
            install(client, launcher, args.dry_run)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
