"""Exercise scoped MCP transcripts over both SDK transports on disposable SQLite."""

from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

import anyio
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.exceptions import McpError
import pytest
import uvicorn

from src.main import app
from src.mcp.scoped import main
from src.mcp.scoped_server import BOOTSTRAP
from src.services import assignment, orchestrator_inventory
from tests.test_v2_assignment_dispatch import INVENTORY, PROOF, REQUIREMENT, dispatch_board
from tests.test_v2_task_planning import board


@asynccontextmanager
async def serve_disposable_api(asgi):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(asgi, lifespan="off", log_config=None, access_log=False))
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(server.serve, [sock])
            with anyio.fail_after(10):
                while not server.started:
                    await anyio.sleep(0.01)
            try:
                yield url
            finally:
                server.should_exit = True


@asynccontextmanager
async def serve_streamable_cli(api_url):
    # Port zero asks the OS for an unused port. Read the bound address from the
    # isolated launcher so fixtures never depend on the configured service port.
    async with await anyio.open_process([sys.executable, "-m", "src.mcp.scoped",
                                         "streamable-http", "--api-url", api_url, "--port", "0"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as process:
        async def drain_stderr():
            async for _ in process.stderr:
                pass

        try:
            output = b""
            with anyio.fail_after(10):
                while True:
                    output += await process.stderr.receive()
                    if address := re.search(rb"running on (http://127\.0\.0\.1:[0-9]+)/?\s", output):
                        break
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(drain_stderr)
                try:
                    yield address[1].decode() + "/mcp/"
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            if process.returncode is None:
                process.terminate()
                with anyio.move_on_after(5, shield=True):
                    await process.wait()
                if process.returncode is None:
                    process.kill()


async def connect(stack, transport, api_url, mcp_url, key):
    if transport == "stdio":
        read, write = await stack.enter_async_context(stdio_client(StdioServerParameters(
            command=sys.executable, args=["-m", "src.mcp.scoped", "stdio", "--api-url", api_url],
            env={"HEADLESS_PM_V2_CREDENTIAL": key},
        )))
    else:
        read, write, _ = await stack.enter_async_context(streamablehttp_client(
            mcp_url, headers={"X-API-Key": key},
        ))
    session = await stack.enter_async_context(ClientSession(read, write))
    init = await session.initialize()
    assert init.instructions == BOOTSTRAP
    return session


def trace(transport, actor, method, result, *, arguments=None, fixture_path=None):
    # These are generated fixtures. Omit transport headers and redact local
    # file roots and even the fake token used to exercise input rejection.
    entry = {"transport": transport, "actor": actor, "method": method, "result": result}
    if arguments is not None:
        entry["arguments"] = {key: value for key, value in arguments.items() if key != "token"}
    line = json.dumps(entry, sort_keys=True)
    print(line.replace(str(fixture_path), "<fixture>") if fixture_path is not None else line)


def test_scoped_stdio_requires_credential_from_host(monkeypatch, capsys):
    monkeypatch.delenv("HEADLESS_PM_V2_CREDENTIAL", raising=False)
    monkeypatch.setattr(sys, "argv", ["scoped", "stdio", "--api-url", "http://127.0.0.1:0"])
    with pytest.raises(SystemExit) as exit_status:
        main()
    assert exit_status.value.code == 2
    assert "host must supply HEADLESS_PM_V2_CREDENTIAL" in capsys.readouterr().err


@pytest.mark.parametrize("transport", ["stdio", "streamable-http"])
async def test_scoped_mcp_handoff(dispatch_board, monkeypatch, tmp_path, transport):
    _, fixtures, ids, task_id, *_ = dispatch_board
    names = ("pm", "first", "second", "developer", "alternative", "reviewer")
    keys = {name: fixtures[name].headers["X-API-Key"] for name in names}
    claim_tokens = []

    async def observe_claim_headers(scope, receive, send):
        async def capture(message):
            if message["type"] == "http.response.start":
                for name, value in message["headers"]:
                    if name.lower() == b"x-assignment-token":
                        claim_tokens.append(value.decode())
            await send(message)

        await app(scope, receive, capture)

    async with AsyncExitStack() as stack:
        api_url = await stack.enter_async_context(serve_disposable_api(observe_claim_headers))
        mcp_url = None
        if transport == "streamable-http":
            mcp_url = await stack.enter_async_context(serve_streamable_cli(api_url))
        sessions = {
            name: await connect(stack, transport, api_url, mcp_url, key) for name, key in keys.items()
        }
        sessions["invalid"] = await connect(stack, transport, api_url, mcp_url, "invalid-fixture-key")
        with pytest.raises(McpError, match="HTTP 401"):
            await sessions["invalid"].list_tools()
        trace(transport, "invalid", "tools/list", "HTTP 401")

        expected = {
            "pm": {"get_identity", "get_plan", "save_plan", "plan_action", "get_recovery_checkpoint",
                   "get_task_submissions", "get_task_executions"},
            "first": {"get_identity", "register_inventory", "list_inventories", "get_model_matches",
                      "reserve_assignment", "list_recovery", "reconcile_assignment", "report_dispatch"},
            "developer": {"get_identity", "get_assignment", "get_context", "report_progress", "report_blocker",
                          "report_worker", "complete_assignment"},
            "reviewer": {"get_identity", "get_assignment", "get_context", "report_progress", "report_blocker",
                         "report_worker", "review_assignment"},
        }
        expected["alternative"] = expected["developer"]
        expected["second"] = expected["first"]
        for actor in names:
            tools = (await sessions[actor].list_tools()).tools
            assert {tool.name for tool in tools} == expected[actor]
            assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)
            trace(transport, actor, "tools/list", sorted(tool.name for tool in tools))

        async def call(actor, name, args=None, denied=None):
            result = await sessions[actor].call_tool(name, args)
            as_json = result.model_dump_json()
            assert all(key not in as_json for key in (*keys.values(), *claim_tokens))
            assert "X-Assignment-Token" not in as_json
            if denied is not None:
                assert result.isError is True
                assert denied in result.content[0].text
                trace(transport, actor, name, result.content[0].text, arguments=args, fixture_path=tmp_path)
                return
            assert not result.isError, result.content
            data = result.structuredContent
            assert data is not None
            assert json.loads(result.content[0].text) == data
            outcome = {**data, "project": "<isolated project context>"} if "project" in data else data
            trace(transport, actor, name, outcome, arguments=args, fixture_path=tmp_path)
            return data

        for actor in names:
            assert (await call(actor, "get_identity"))["identity_id"] == ids[actor]
        plan = {"revision": 0, "priority": 60, "proof_request": PROOF,
                "model_requirements": {"developer": REQUIREMENT, "qa": REQUIREMENT}}
        session_arg = {"session_id": "mcp-test"}
        await call("invalid", "get_identity", denied="HTTP 401")
        await call("pm", "reserve_assignment", denied="HTTP 403")
        await call("first", "get_plan", {"task_id": task_id}, denied="HTTP 403")
        await call("developer", "save_plan", {"task_id": task_id, "plan": plan}, denied="HTTP 403")
        await call("reviewer", "get_task_executions", {"task_id": task_id}, denied="HTTP 403")
        await call("developer", "get_plan", {"task_id": task_id, "role": "pm"}, denied="HTTP 403")
        await call("pm", "get_plan", {"task_id": task_id, "role": "pm"}, denied="Invalid tool arguments")
        await call("pm", "save_plan", {"task_id": task_id, "plan": plan})

        await call("first", "register_inventory", {**session_arg, "inventory": INVENTORY})

        async def reserve(run_id, actor):
            return await call("first", "reserve_assignment", {**session_arg, "request": {
                "run_id": run_id, "worker_identity_id": ids[actor],
            }})

        started = time.monotonic()
        assert await reserve("idle", "developer") == {"status": "idle", "reason": "no_eligible_stage"}
        assert time.monotonic() - started < 5
        release = {"task_id": task_id, "action": "release", "request": {"revision": 1, "notes": "Fixture release"}}
        await call("pm", "plan_action", release)
        await call("pm", "plan_action", release, denied="HTTP 409")
        assert await reserve("idle", "developer") == {"status": "idle", "reason": "no_eligible_stage"}
        hold = await reserve("first-pass", "developer")
        assert hold == await reserve("first-pass", "developer")
        assert set(hold) == {"status", "assignment_id", "responsibility", "provider", "model_id",
                             "reasoning_effort", "model_requirement", "expires_at"}
        task = {"assignment_id": hold["assignment_id"]}
        for name in ("get_context", "get_assignment"):
            await call("alternative", name, task, denied="HTTP 404")
        await call("first", "get_context", task, denied="HTTP 403")
        await call("developer", "get_context", task, denied="HTTP 409")

        # Server authorization applies separately from the MCP tool registry.
        async with httpx.AsyncClient(base_url=api_url, trust_env=False) as raw:
            matrix = [
                ("developer", "PUT", f"/tasks/{task_id}/plan", plan, 403),
                ("pm", "PUT", "/orchestrator/sessions/manual", INVENTORY, 403),
                ("alternative", "POST", f"/assignments/{hold['assignment_id']}/claim", None, 404),
                ("alternative", "GET", f"/assignments/{hold['assignment_id']}/context", None, 404),
                ("reviewer", "GET", f"/tasks/{task_id}/executions", None, 403),
            ]
            for actor, method, endpoint, body, status in matrix:
                response = await raw.request(method, f"/api/v2{endpoint}", json=body,
                                             headers={"X-API-Key": keys[actor]})
                assert response.status_code == status
                trace(transport, actor, f"REST {method} {endpoint}", status)

        claim = await call("developer", "get_assignment", task)
        assert claim["proof_request"] == PROOF
        assert claim["proof_required"] is True
        assert claim["instructions"] == "Scoped developer instructions"
        assert set(claim["allowed_actions"]).issubset(expected["developer"])
        assert claim == await call("developer", "get_context", task)
        await call("developer", "get_assignment", task, denied="HTTP 409")
        for name in ("get_context", "get_assignment"):
            await call("alternative", name, task, denied="HTTP 404")

        await call("first", "report_dispatch", {**session_arg, "run_id": "first-pass", "report": {
            "request_id": "started", "phase": "started",
        }})
        await call("second", "report_dispatch", {**session_arg, "run_id": "first-pass", "report": {
            "request_id": "started", "phase": "started",
        }}, denied="HTTP 404")
        checkpoint = {**task, "request": {"request_id": "checkpoint", "notes": "Saved partial work"}}
        receipt = await call("developer", "report_progress", checkpoint)
        assert receipt == await call("developer", "report_progress", checkpoint)
        await call("developer", "report_progress", {**checkpoint, "token": "invalid-fixture-token"},
                   denied="Invalid tool arguments")
        await call("alternative", "report_progress", checkpoint, denied="HTTP 409")

        now = assignment._utcnow() + timedelta(minutes=6)
        monkeypatch.setattr(assignment, "_utcnow", lambda: now)
        monkeypatch.setattr(orchestrator_inventory, "_utcnow", lambda: now)
        await call("developer", "report_progress", checkpoint, denied="HTTP 409")
        sessions["first"] = await connect(stack, transport, api_url, mcp_url, keys["first"])
        await call("first", "register_inventory", {**session_arg, "inventory": INVENTORY})
        recovery = await call("first", "list_recovery", session_arg)
        assert recovery["items"][0]["state"] == "lost_child"
        assert (await call("first", "reconcile_assignment", {**session_arg, **task, "request": {
            "state": "lost_child",
        }}))["outcome"] == "released"
        assert (await call("pm", "get_recovery_checkpoint", {
            "task_id": task_id, "responsibility": "developer",
        }))["notes"] == "Saved partial work"
        resumed = await reserve("resume", "developer")
        task = {"assignment_id": resumed["assignment_id"]}
        sessions["developer"] = await connect(stack, transport, api_url, mcp_url, keys["developer"])
        context = await call("developer", "get_assignment", task)
        assert context["checkpoint"]["notes"] == "Saved partial work"
        await call("developer", "report_worker", {**task, "report": {
            "request_id": "finished", "phase": "finished", "outcome": "completed",
        }})

        proof = tmp_path / "proof.txt"
        proof.write_text("Reproducible result\n")
        patch = tmp_path / "contribution.patch"
        patch.write_text("Fixture contribution\n")
        submit = {**task, "request": {"request_id": "submit", "contribution": "Ran fixture", "base": "base",
                                     "patch_ref": str(patch), "test_results": ["pass"], "gaps": []}}
        await call("developer", "complete_assignment", submit, denied="HTTP 422")
        submit["request"]["proof_ref"] = str(proof)
        submission = await call("developer", "complete_assignment", submit)
        assert submission == await call("developer", "complete_assignment", submit)
        await call("alternative", "complete_assignment", submit, denied="HTTP 409")
        qa_hold = await reserve("review", "reviewer")
        qa_task = {"assignment_id": qa_hold["assignment_id"]}
        qa_context = await call("reviewer", "get_assignment", qa_task)
        previous, = qa_context["submissions"]
        assert previous["execution_id"] == submission["execution_id"]
        assert Path(previous["proof_ref"]).read_text() == "Reproducible result\n"
        await call("reviewer", "complete_assignment", submit, denied="HTTP 403")
        verdict = {**qa_task, "request": {
            "request_id": "verified", "submission_id": previous["execution_id"], "verdict": "approved",
            "findings": "Proof opened and fixture replayed", "proof_access": "verified", "developer_rating": 5,
        }}
        await call("developer", "review_assignment", verdict, denied="HTTP 403")
        review = await call("reviewer", "review_assignment", verdict)
        assert review == await call("reviewer", "review_assignment", verdict)
        trace(transport, "reviewer", "proof opened", {"reference": "proof.txt", "verified": True})
        history, = (await call("pm", "get_task_submissions", {"task_id": task_id}))["items"]
        assert history["review"]["verdict"] == "approved"
        assert Path(history["proof_ref"]).read_text() == proof.read_text()
        traces = await call("pm", "get_task_executions", {"task_id": task_id})
        assert {entry["run_id"] for entry in traces["items"]} >= {"first-pass", "resume", "review"}
        assert len(set(claim_tokens)) == 3
