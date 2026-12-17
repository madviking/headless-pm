"""Characterize the Streamable HTTP MCP and Python client against v1 task requests."""

import asyncio
import json

import httpx
import pytest
import requests

from headless_pm_client import HeadlessPMClient
from src.mcp.streamable_http_server import StreamableHTTPMCPServer


BASE_URL = "http://headless-pm.invalid"
SESSION = {
    "agent_id": "developer",
    "agent_role": "backend_dev",
    "agent_skill_level": "senior",
}


@pytest.fixture
def clients(monkeypatch):
    def connect(respond):
        captured = []

        def dispatch(request):
            captured.append(request)
            assert request.url.host == "headless-pm.invalid"
            return respond(request)

        async def call_mcp(name, arguments):
            server = StreamableHTTPMCPServer(base_url=BASE_URL)
            await server.client.aclose()
            server.sessions["developer-session"] = SESSION.copy()
            async with (
                httpx.AsyncClient(transport=httpx.MockTransport(dispatch)) as upstream,
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=server.app),
                    base_url="http://mcp.invalid",
                ) as client,
            ):
                server.client = upstream
                response = await client.post(
                    "/",
                    headers={"X-Session-ID": "developer-session"},
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    },
                )
            response.raise_for_status()
            result = response.json()["result"]
            if result.get("isError"):
                return result
            return json.loads(result["content"][0]["text"])

        def send(_session, prepared, **_kwargs):
            result = dispatch(
                httpx.Request(prepared.method, prepared.url, content=prepared.body)
            )
            response = requests.Response()
            response.request = prepared
            response.url = prepared.url
            response.status_code = result.status_code
            response._content = result.content
            return response

        monkeypatch.setattr(requests.Session, "send", send)
        return HeadlessPMClient(base_url=BASE_URL, api_key="fixture-only"), call_mcp, captured

    return connect


def test_v1_task_creation_fields_disagree(clients):
    fields = {
        "feature_id": 8,
        "title": "Add status history",
        "description": "Record status transitions",
        "target_role": "backend_dev",
        "difficulty": "senior",
        "complexity": "minor",
        "branch": "main",
    }
    rejection = {"detail": "Missing task creation fields or agent_id"}

    def respond(request):
        assert request.method == "POST"
        assert request.url.path == "/api/v1/tasks/create"
        if set(fields) <= json.loads(request.content).keys() and request.url.params.get("agent_id"):
            return httpx.Response(200, json={"id": 42})
        return httpx.Response(422, json=rejection)

    python, mcp, captured = clients(respond)
    assert python.create_task(**fields, agent_id="planner") == {"id": 42}
    assert asyncio.run(mcp("create_task", fields)) == rejection

    python_request, mcp_request = captured
    assert dict(python_request.url.params) == {"agent_id": "planner"}
    assert json.loads(python_request.content) == fields
    assert dict(mcp_request.url.params) == {}
    assert json.loads(mcp_request.content) == {
        "title": fields["title"],
        "description": fields["description"],
        "complexity": fields["complexity"],
        "role": "backend_dev",
        "skill_level": "senior",
    }


def test_v1_streamable_mcp_reports_invalid_pickup_as_idle(clients):
    def respond(request):
        assert request.method == "GET"
        assert request.url.path == "/api/v1/tasks/next"
        if "level" in request.url.params:
            return httpx.Response(200, content=b"null")
        return httpx.Response(400, json={"detail": "Missing required parameter 'level'"})

    python, mcp, captured = clients(respond)
    assert python.get_next_task("backend_dev", "senior") is None
    assert asyncio.run(mcp("get_next_task", {})) == {"message": "No tasks available"}
    assert [dict(request.url.params) for request in captured] == [
        {"role": "backend_dev", "level": "senior"},
        {"role": "backend_dev", "skill_level": "senior"},
    ]


@pytest.mark.parametrize(
    ("tool", "method", "suffix", "data"),
    [
        ("lock_task", "POST", "lock", {}),
        (
            "update_task_status",
            "PUT",
            "status",
            {"status": "dev_done", "notes": "Checks passed"},
        ),
    ],
)
def test_v1_streamable_mcp_reports_rejected_write(clients, tool, method, suffix, data):
    def respond(request):
        assert request.method == method
        assert request.url.path == f"/api/v1/tasks/42/{suffix}"
        if "agent_id" not in request.url.params:
            return httpx.Response(422, json={"detail": "Missing query parameter 'agent_id'"})
        return httpx.Response(409, json={"detail": "Task already locked by another agent"})

    python, mcp, captured = clients(respond)
    with pytest.raises(requests.HTTPError) as failure:
        getattr(python, tool)(task_id=42, agent_id="developer", **data)
    assert failure.value.response.status_code == 409

    result = asyncio.run(mcp(tool, {"task_id": 42, **data}))
    assert result["isError"]
    assert "409 Conflict" in result["content"][0]["text"]
    python_request, mcp_request = captured
    assert dict(python_request.url.params) == {"agent_id": "developer"}
    assert json.loads(python_request.content or b"{}") == data
    assert dict(mcp_request.url.params) == {"agent_id": "developer"}
    assert json.loads(mcp_request.content or b"{}") == data
