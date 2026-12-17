"""Verify the standalone MCP launcher without using a running API or client config."""

from pathlib import Path
import shutil
import subprocess
import sys

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from setup.mcp_stdio import check_api, read_config


@pytest.fixture
def local_install(tmp_path):
    source = Path(__file__).resolve().parents[1]
    repo = tmp_path / "installed repo"
    script = repo / "setup" / "mcp_stdio.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(source / "setup" / script.name, script)
    (repo / "src").symlink_to(source / "src", target_is_directory=True)
    caller = tmp_path / "caller"
    caller.mkdir()
    return repo, script, caller


def test_read_config_prefers_repository_key_and_leaves_expansion_literal(tmp_path, monkeypatch):
    monkeypatch.setenv("INHERITED_KEY", "wrong")
    monkeypatch.setenv("HEADLESS_PM_URL", "http://remote.invalid")
    env_file = tmp_path / ".env"
    env_file.write_text(
        "API_KEY_HEADLESS_PM='${INHERITED_KEY}'\n"
        "API_KEY=fallback\n"
        "SERVICE_PORT=7001\n"
        "HEADLESS_PM_URL=http://ignored.invalid\n"
    )
    assert read_config(env_file) == ("http://127.0.0.1:7001", "${INHERITED_KEY}")


@pytest.mark.parametrize("name", ["API_KEY", "HEADLESS_PM_API_KEY"])
def test_read_config_supports_key_aliases_and_default_port(tmp_path, name):
    env_file = tmp_path / ".env"
    env_file.write_text(f"{name}=fixture-key\n")
    assert read_config(env_file) == ("http://127.0.0.1:6969", "fixture-key")


def test_read_config_rejects_bad_port_without_disclosing_secrets(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("API_KEY=fixture-key\nSERVICE_PORT=99999\n")
    with pytest.raises(ValueError, match="SERVICE_PORT") as error:
        read_config(env_file)
    assert "fixture-key" not in str(error.value)


@pytest.mark.parametrize(
    ("status", "payload", "message"),
    [
        (200, [], None),
        (401, {"detail": "fixture-key"}, "rejected"),
        (200, {"detail": "fixture-key"}, "unexpected"),
    ],
)
def test_read_only_api_check(monkeypatch, status, payload, message):
    original_client = httpx.Client

    def respond(request):
        assert request.method == "GET"
        assert str(request.url) == "http://127.0.0.1:6969/api/v1/tasks?status=pending"
        assert request.headers["X-API-Key"] == "fixture-key"
        return httpx.Response(status, json=payload)

    def mock_client(*, timeout, trust_env):
        assert timeout == 3.0
        assert trust_env is False
        return original_client(transport=httpx.MockTransport(respond))

    monkeypatch.setattr(httpx, "Client", mock_client)
    if message is None:
        check_api("http://127.0.0.1:6969", "fixture-key")
    else:
        with pytest.raises(ValueError, match=message) as error:
            check_api("http://127.0.0.1:6969", "fixture-key")
        assert "fixture-key" not in str(error.value)


def test_launcher_missing_repository_configuration_uses_stderr(local_install):
    _, script, caller = local_install
    (caller / ".env").write_text("API_KEY=caller-key\n")
    completed = subprocess.run(
        [sys.executable, str(script)], cwd=caller, capture_output=True, timeout=10
    )

    assert completed.returncode == 1
    assert completed.stdout == b""
    assert b".env is missing" in completed.stderr
    assert b"caller-key" not in completed.stderr


async def test_absolute_launcher_exposes_sdk_tools_from_arbitrary_cwd(local_install):
    repo, script, caller = local_install
    (repo / ".env").write_text("API_KEY=fixture-key\n")
    (caller / "mcp_token_usage.json").write_text("unrelated caller content")
    settings = StdioServerParameters(
        command=sys.executable,
        args=[str(script)],
        cwd=caller,
        env={
            "HEADLESS_PM_URL": "http://remote.invalid",
            "HTTP_PROXY": "invalid-proxy-scheme://proxy.invalid",
            "HTTPS_PROXY": "invalid-proxy-scheme://proxy.invalid",
            "ALL_PROXY": "invalid-proxy-scheme://proxy.invalid",
        },
    )
    async with stdio_client(settings) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            initialized = await session.initialize()
            assert initialized.serverInfo.name == "headless-pm"
            listed = await session.list_tools()
            assert {"get_next_task", "create_task", "update_task_status"} <= {
                tool.name for tool in listed.tools
            }
    assert (caller / "mcp_token_usage.json").read_text() == "unrelated caller content"
