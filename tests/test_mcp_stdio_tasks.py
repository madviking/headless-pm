"""Exercise the stdio registry through the MCP SDK without network access."""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session

from pydantic import AnyUrl

from src.mcp.server import HeadlessPMMCPServer
from src.models.enums import TaskStatus


TASK = {
    "feature_id": 12,
    "title": "Build an example",
    "description": "Exercise the task tools",
    "target_role": "backend_dev",
    "difficulty": "senior",
    "branch": "example",
}


@pytest.fixture
def sdk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("HEADLESS_PM_URL", raising=False)
    monkeypatch.setenv("API_KEY_HEADLESS_PM", "isolated-mcp-test")

    calls = []
    registered_agents = {}

    def respond(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, dict(request.url.params), body))

        if request.url.path == "/api/v1/register":
            if body["agent_id"] == "rejected":
                return httpx.Response(403, json={"detail": "Registration rejected"})
            agent = registered_agents.setdefault(body["agent_id"], body)
            return httpx.Response(200, json={"agent": agent})
        if request.method == "GET" and request.url.path == "/api/v1/services":
            return httpx.Response(503, json={"detail": "Unavailable"})
        if request.url.path == "/api/v1/tasks/next":
            return httpx.Response(200, content=b"null")
        if request.url.path == "/api/v1/tasks/create":
            return httpx.Response(200, json={"id": 42, "title": body["title"]})
        if request.url.path == "/api/v1/epics":
            if request.method == "POST":
                if body["name"] == "Rejected":
                    return httpx.Response(403, json={"detail": "Epic creation forbidden"})
                return httpx.Response(200, json={"id": 7, **body})
            return httpx.Response(200, json=[{"id": 7, "name": "Transition"}])
        if request.url.path == "/api/v1/features" and request.method == "POST":
            return httpx.Response(200, json={"id": 12, **body})
        if request.url.path == "/api/v1/features/7":
            return httpx.Response(200, json=[{"id": 12, "epic_id": 7, "name": "Baseline"}])
        if request.url.path.endswith("/lock"):
            return httpx.Response(409, json={"detail": "Already locked"})
        return httpx.Response(200, json={"ok": True})

    @asynccontextmanager
    async def connect():
        monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", lambda *args: None)
        backend = HeadlessPMMCPServer(base_url="http://stdio.invalid")
        await backend.client.aclose()
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http_client:
            backend.client = http_client
            async with create_connected_server_and_client_session(backend.server) as session:
                yield session, calls

    return connect


@pytest.mark.asyncio
async def test_stdio_task_tools_send_v1_requests(sdk):
    async with sdk() as (session, calls):
        schemas = {tool.name: tool.inputSchema for tool in (await session.list_tools()).tools}
        assert set(schemas["create_task"]["required"]) == set(TASK)
        assert set(schemas["update_task_status"]["properties"]["status"]["enum"]) == {
            status.value for status in TaskStatus
        }
        assert not (await session.call_tool(
            "register_agent", {"agent_id": "developer", "role": "backend_dev"}
        )).isError
        assert not (await session.call_tool("create_task", TASK)).isError

        conflict = await session.call_tool("lock_task", {"task_id": 42})
        assert conflict.isError
        assert "409" in conflict.content[0].text

        assert not (await session.call_tool(
            "update_task_status", {"task_id": 42, "status": "qa_done", "notes": "Reviewed"}
        )).isError
        idle = await session.call_tool("get_next_task", {})
        assert not idle.isError
        assert idle.content[0].text == "No tasks available"

        assert calls == [
            ("POST", "/api/v1/register", {}, {
                "agent_id": "developer", "role": "backend_dev", "level": "senior",
                "connection_type": "mcp",
            }),
            ("POST", "/api/v1/tasks/create", {"agent_id": "developer"}, {**TASK, "complexity": "major"}),
            ("POST", "/api/v1/tasks/42/lock", {"agent_id": "developer"}, None),
            ("PUT", "/api/v1/tasks/42/status", {"agent_id": "developer"}, {
                "status": "qa_done", "notes": "Reviewed",
            }),
            ("GET", "/api/v1/tasks/next", {"role": "backend_dev", "level": "senior", "timeout": "0"}, None),
        ]


@pytest.mark.asyncio
async def test_stdio_failed_registration_does_not_authorize_mutations(sdk):
    async with sdk() as (session, calls):
        result = await session.call_tool("register_agent", {"agent_id": "rejected", "role": "pm"})
        assert result.isError
        assert "403" in result.content[0].text

        for tool, args in (
            ("create_task", TASK),
            ("lock_task", {"task_id": 42}),
            ("update_task_status", {"task_id": 42, "status": "created"}),
            ("get_mentions", {}),
        ):
            result = await session.call_tool(tool, args)
            assert result.isError
            assert "register_agent" in result.content[0].text

        assert [path for _, path, _, _ in calls] == ["/api/v1/register"]

        assert not (await session.call_tool(
            "register_agent", {"agent_id": "developer", "role": "backend_dev", "skill_level": "junior"}
        )).isError
        assert (await session.call_tool(
            "register_agent", {"agent_id": "rejected", "role": "pm"}
        )).isError
        assert not (await session.call_tool("create_task", {**TASK, "complexity": "minor"})).isError
        assert calls[-1][2:] == ({"agent_id": "developer"}, {**TASK, "complexity": "minor"})


@pytest.mark.asyncio
async def test_stdio_reregistration_uses_v1_stored_role_and_level(sdk):
    async with sdk() as (session, calls):
        first = await session.call_tool(
            "register_agent", {"agent_id": "developer", "role": "backend_dev", "skill_level": "junior"}
        )
        assert not first.isError

        updated = await session.call_tool(
            "register_agent", {"agent_id": "developer", "role": "pm", "skill_level": "principal"}
        )
        assert not updated.isError
        assert "backend_dev (junior)" in updated.content[0].text

        assert not (await session.call_tool("get_next_task", {})).isError
        assert calls[-1][2] == {"role": "backend_dev", "level": "junior", "timeout": "0"}


@pytest.mark.asyncio
async def test_stdio_document_service_and_changes_use_v1_contracts(sdk):
    async with sdk() as (session, calls):
        assert not (await session.call_tool(
            "register_agent", {"agent_id": "developer", "role": "backend_dev"}
        )).isError
        assert (await session.call_tool("poll_changes", {})).isError

        service = {"service_name": "example", "service_url": "http://example.invalid"}
        since = "2026-12-17T10:00:00"
        for tool, args in (
            ("create_document", {
                "title": "Progress", "content": "Ready @reviewer", "mentions": ["qa"],
            }),
            ("register_service", {**service, "health_check_url": "http://example.invalid/health"}),
            ("register_service", service),
            ("send_heartbeat", {"service_name": "example"}),
            ("poll_changes", {"since_timestamp": since}),
        ):
            result = await session.call_tool(tool, args)
            assert not result.isError, result.content

        owner = {"agent_id": "developer"}
        assert calls[1:] == [
            ("POST", "/api/v1/documents", {"author_id": "developer"}, {
                "title": "Progress", "content": "Ready @reviewer\n\n@qa", "doc_type": "update",
            }),
            ("POST", "/api/v1/services/register", owner, {
                "service_name": "example", "ping_url": "http://example.invalid/health",
            }),
            ("POST", "/api/v1/services/register", owner, {
                "service_name": "example", "ping_url": "http://example.invalid",
            }),
            ("POST", "/api/v1/services/example/heartbeat", owner, None),
            ("GET", "/api/v1/changes", {**owner, "since": since}, None),
        ]


@pytest.mark.asyncio
async def test_stdio_lists_and_reads_json_resources(sdk):
    async with sdk() as (session, calls):
        listed = await session.list_resources()
        resources = {str(resource.uri): resource for resource in listed.resources}
        expected = {
            "headless-pm://tasks/list": ("/api/v1/tasks", {}),
            "headless-pm://agents/list": ("/api/v1/agents", {}),
            "headless-pm://documents/recent": ("/api/v1/documents", {"limit": "20"}),
            "headless-pm://services/status": ("/api/v1/services", {}),
            "headless-pm://changelog/recent": ("/api/v1/changelog", {"limit": "50"}),
            "headless-pm://context/project": ("/api/v1/context", {}),
        }
        assert resources.keys() == expected.keys()
        for uri, (path, params) in expected.items():
            resource = resources[uri]
            assert resource.mimeType == "application/json"
            if uri == "headless-pm://services/status":
                with pytest.raises(McpError, match="503"):
                    await session.read_resource(resource.uri)
            else:
                result = await session.read_resource(resource.uri)
                (content,) = result.contents
                assert content.uri == resource.uri
                assert content.mimeType == resource.mimeType
                assert json.loads(content.text) == {"ok": True}
            assert calls[-1] == ("GET", path, params, None)

        assert len(calls) == len(expected)
        with pytest.raises(McpError, match="Unknown resource URI"):
            await session.read_resource(AnyUrl("https://unlisted.invalid/resource"))
        assert len(calls) == len(expected)


@pytest.mark.asyncio
async def test_stdio_creates_and_lists_project_hierarchy(sdk):
    async with sdk() as (session, calls):
        epic = {"name": "Transition", "description": "Deliver the transition"}
        feature = {"epic_id": 7, "name": "Baseline", "description": "Capture v1 behavior"}

        assert (await session.call_tool("create_epic", epic)).isError
        assert (await session.call_tool("create_feature", feature)).isError
        assert calls == []

        assert not (await session.call_tool(
            "register_agent", {"agent_id": "planner", "role": "pm"}
        )).isError
        for tool, args, expected in (
            ("create_epic", epic, {"id": 7, **epic}),
            ("list_epics", {}, [{"id": 7, "name": "Transition"}]),
            ("create_feature", feature, {"id": 12, **feature}),
            ("list_features", {"epic_id": 7}, [{"id": 12, "epic_id": 7, "name": "Baseline"}]),
        ):
            result = await session.call_tool(tool, args)
            assert not result.isError, result.content
            assert json.loads(result.content[0].text) == expected

        denied = await session.call_tool("create_epic", {**epic, "name": "Rejected"})
        assert denied.isError
        assert "403" in denied.content[0].text
        assert calls[1:] == [
            ("POST", "/api/v1/epics", {"agent_id": "planner"}, epic),
            ("GET", "/api/v1/epics", {}, None),
            ("POST", "/api/v1/features", {"agent_id": "planner"}, feature),
            ("GET", "/api/v1/features/7", {}, None),
            ("POST", "/api/v1/epics", {"agent_id": "planner"}, {**epic, "name": "Rejected"}),
        ]
