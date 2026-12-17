import json
import subprocess
import sys

import pytest

from setup import connect_mcp


def test_registers_both_via_official_user_scope_commands(monkeypatch, tmp_path):
    commands = stub_clients(monkeypatch, tmp_path)
    assert connect_mcp.main([]) == 0
    launch = [sys.executable, str(connect_mcp.LAUNCHER)]
    assert commands == [
        [*launch, "--check"],
        ["/cli/codex", "mcp", "add", "headless-pm", "--", *launch],
        [
            "/cli/claude", "mcp", "add", "--scope", "user", "--transport", "stdio",
            "headless-pm", "--", *launch,
        ],
    ]


def test_dry_run_does_not_run_clients(monkeypatch, tmp_path, capsys):
    commands = stub_clients(monkeypatch, tmp_path)
    assert connect_mcp.main(["--client", "claude", "--dry-run"]) == 0
    assert commands == []
    assert "Claude Code would run /cli/claude" in capsys.readouterr().out


def test_existing_client_entries_are_preserved(monkeypatch, tmp_path, capsys):
    commands = stub_clients(monkeypatch, tmp_path)
    codex = tmp_path / "codex" / "config.toml"
    claude = tmp_path / "claude" / ".claude.json"
    codex.write_text(
        f"[mcp_servers.headless-pm]\ncommand = {json.dumps(sys.executable)}\n"
        f"args = [{json.dumps(str(connect_mcp.LAUNCHER))}]\n"
    )
    claude.write_text(json.dumps({
        "mcpServers": {"headless-pm": {"command": "existing-secret-command"}},
    }))

    assert connect_mcp.main([]) == 1
    assert commands == [[sys.executable, str(connect_mcp.LAUNCHER), "--check"]]
    output = capsys.readouterr()
    assert "Codex already has this" in output.out
    assert "claude mcp remove --scope user headless-pm" in output.err
    assert "existing-secret-command" not in output.out + output.err


def test_failed_registration_does_not_prevent_other_client(monkeypatch, tmp_path, capsys):
    commands = stub_clients(monkeypatch, tmp_path)

    def fake_run(command, **kwargs):
        commands.append(command)
        if command[0] == "/cli/codex":
            raise subprocess.CalledProcessError(1, command, stderr="secret-output")

    monkeypatch.setattr(connect_mcp.subprocess, "run", fake_run)
    assert connect_mcp.main([]) == 1
    assert len(commands) == 3
    output = capsys.readouterr()
    assert "Codex registration could not be confirmed" in output.err
    assert "Claude Code registered Headless PM" in output.out
    assert "secret-output" not in output.out + output.err


def test_failed_launcher_check_blocks_all_client_changes(monkeypatch, tmp_path, capsys):
    commands = stub_clients(monkeypatch, tmp_path)

    def fake_run(command, **kwargs):
        commands.append(command)
        raise subprocess.CalledProcessError(1, command, stderr="secret-output")

    monkeypatch.setattr(connect_mcp.subprocess, "run", fake_run)
    with pytest.raises(SystemExit) as error:
        connect_mcp.main([])
    assert error.value.code == 1
    assert commands == [[sys.executable, str(connect_mcp.LAUNCHER), "--check"]]
    output = capsys.readouterr()
    assert "API check failed" in output.err
    assert "secret-output" not in output.err


def test_malformed_settings_block_registration(monkeypatch, tmp_path, capsys):
    commands = stub_clients(monkeypatch, tmp_path)
    (tmp_path / "codex" / "config.toml").write_text("mcp_servers = 'invalid'")
    assert connect_mcp.main(["--client", "codex"]) == 1
    assert commands == [[sys.executable, str(connect_mcp.LAUNCHER), "--check"]]
    assert "Could not read Codex user MCP settings" in capsys.readouterr().err


def stub_clients(monkeypatch, tmp_path):
    commands = []
    launcher = tmp_path / "mcp_stdio.py"
    launcher.touch()
    monkeypatch.setattr(connect_mcp, "LAUNCHER", launcher)
    monkeypatch.setattr(connect_mcp.shutil, "which", lambda client: f"/cli/{client}")
    monkeypatch.setattr(connect_mcp.subprocess, "run", lambda command, **_: commands.append(command))
    monkeypatch.setenv("HOME", str(tmp_path))
    for env, directory in [("CODEX_HOME", "codex"), ("CLAUDE_CONFIG_DIR", "claude")]:
        path = tmp_path / directory
        path.mkdir()
        monkeypatch.setenv(env, str(path))
    return commands
