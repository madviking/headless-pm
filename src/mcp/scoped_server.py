"""Credential-scoped MCP over stdio and Streamable HTTP."""

from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
import json
from typing import Annotated, Any, Literal

import httpx
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import McpError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, create_model
from pydantic_core import to_jsonable_python
from starlette.applications import Starlette
from starlette.routing import Mount

from src.client import AssignmentClaim, ScopedClient
from src.models.identity import IdentityResponsibility as Role
from src.services.assignment import AssignmentID, ProgressInput, RecoveryInput, ReserveInput
from src.services.execution import DispatchReport, WorkerReport
from src.services.orchestrator_inventory import InventoryInput, SessionID
from src.services.submission import ReviewInput, SubmissionInput
from src.services.task_planning import ModelStage, PlanInput, PlanningAction


BOOTSTRAP = (
    "Connect to Headless PM through MCP. Call get_assignment with assignment ID <assignment ID>. "
    "Follow its instructions and repository rules. Record progress, then submit your result "
    "or report a blocker. End this run."
)
TaskID = Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]
WORKERS = (Role.DEVELOPER, Role.QA)
ALL_ROLES = (Role.PM, Role.ORCHESTRATOR, *WORKERS)
RETRY_WINDOW = timedelta(minutes=5)


@dataclass(frozen=True)
class Tool:
    description: str
    roles: tuple[Role, ...]
    operation: Callable[..., Awaitable[Any]]
    arguments: type[BaseModel]
    uses_claim: bool


def tool(
    description: str, roles: tuple[Role, ...], operation: Callable[..., Awaitable[Any]],
    *, uses_claim: bool = False, **fields: Any,
) -> Tool:
    arguments = create_model(
        "Arguments", __config__=ConfigDict(extra="forbid"),
        **{name: (field_type, ...) for name, field_type in fields.items()},
    )
    return Tool(description, roles, operation, arguments, uses_claim)


TOOLS = {
    "get_identity": tool("Read the identity and grants for this credential.", ALL_ROLES, ScopedClient.identity),
    "get_plan": tool("Read a task plan.", (Role.PM,), ScopedClient.get_plan, task_id=TaskID),
    "save_plan": tool("Save a plan using its current revision.", (Role.PM,), ScopedClient.save_plan,
                      task_id=TaskID, plan=PlanInput),
    "plan_action": tool("Release, block or unblock a planned task.", (Role.PM,), ScopedClient.plan_action,
                        task_id=TaskID, action=Literal["release", "block", "unblock"], request=PlanningAction),
    "get_recovery_checkpoint": tool("Read a saved checkpoint for a PM decision.", (Role.PM,),
                                    ScopedClient.recovery_checkpoint, task_id=TaskID, responsibility=ModelStage),
    "get_task_submissions": tool("Read a task's submissions, proof and reviews.", (Role.PM,),
                                 ScopedClient.task_submissions, task_id=TaskID),
    "get_task_executions": tool("Read a task's execution history.", (Role.PM,),
                                ScopedClient.task_executions, task_id=TaskID),
    "register_inventory": tool("Register or refresh an orchestrator's model inventory.", (Role.ORCHESTRATOR,),
                               ScopedClient.register_inventory, session_id=SessionID, inventory=InventoryInput),
    "list_inventories": tool("List active orchestrator inventories.", (Role.ORCHESTRATOR,),
                             ScopedClient.list_inventories),
    "get_model_matches": tool("Check model eligibility for a stage.", (Role.ORCHESTRATOR,),
                              ScopedClient.model_matches, session_id=SessionID, task_id=TaskID,
                              responsibility=ModelStage),
    "reserve_assignment": tool("Reserve one stage for an intended worker or return immediate idle.",
                               (Role.ORCHESTRATOR,), ScopedClient.reserve_assignment,
                               session_id=SessionID, request=ReserveInput),
    "list_recovery": tool("Inspect live and expired assignments for recovery.", (Role.ORCHESTRATOR,),
                          ScopedClient.list_recovery, session_id=SessionID),
    "reconcile_assignment": tool("Record recovery of an interrupted assignment.", (Role.ORCHESTRATOR,),
                                 ScopedClient.reconcile_assignment, session_id=SessionID,
                                 assignment_id=AssignmentID, request=RecoveryInput),
    "report_dispatch": tool("Record an event on the orchestrator's own dispatch run.", (Role.ORCHESTRATOR,),
                            ScopedClient.report_dispatch, session_id=SessionID, run_id=SessionID,
                            report=DispatchReport),
    "get_assignment": tool("Claim a reservation and read its worker context.", WORKERS,
                           ScopedClient.claim_assignment, assignment_id=AssignmentID),
    "get_context": tool("Read context for your active assignment.", WORKERS,
                        ScopedClient.assignment_context, assignment_id=AssignmentID),
    "report_progress": tool("Save a checkpoint and renew your assignment.", WORKERS,
                            partial(ScopedClient.assignment_progress, action="progress"),
                            uses_claim=True, assignment_id=AssignmentID, request=ProgressInput),
    "report_blocker": tool("Preserve an assignment blocker for a PM decision.", WORKERS,
                           partial(ScopedClient.assignment_progress, action="blocker"),
                           uses_claim=True, assignment_id=AssignmentID, request=ProgressInput),
    "report_worker": tool("Record an execution event for your assignment.", WORKERS,
                          ScopedClient.report_worker, uses_claim=True,
                          assignment_id=AssignmentID, report=WorkerReport),
    "complete_assignment": tool("Submit your development contribution with its proof.", (Role.DEVELOPER,),
                                ScopedClient.complete_assignment, uses_claim=True,
                                assignment_id=AssignmentID, request=SubmissionInput),
    "review_assignment": tool("Record an independent verdict and rating for your review assignment.", (Role.QA,),
                              ScopedClient.review_assignment, uses_claim=True,
                              assignment_id=AssignmentID, request=ReviewInput),
}


class ScopedMCP:
    def __init__(self, http: httpx.AsyncClient, stdio_credential: str | None = None):
        self.server = Server("headless-pm-v2", instructions=BOOTSTRAP)
        self.http = http
        self.stdio_credential = SecretStr(stdio_credential) if stdio_credential else None
        # Keep retries available to the claiming credential in this process only.
        # The API independently checks the lease on every write.
        self.claims: dict[tuple[bytes, str], tuple[SecretStr, datetime]] = {}
        self.server.list_tools()(self.list_tools)
        self.server.request_handlers[types.CallToolRequest] = self.call_tool

    def _credential(self) -> SecretStr:
        if self.stdio_credential is not None:
            return self.stdio_credential
        request = self.server.request_context.request
        return SecretStr(request.headers.get("X-API-Key", "") if request is not None else "")

    @staticmethod
    def _failure(error: Exception) -> str:
        # Never forward validation inputs, raw upstream bodies or exception representations.
        if isinstance(error, httpx.HTTPStatusError):
            status = error.response.status_code
            detail = {
                401: "Invalid v2 credential",
                403: "Operation denied",
                404: "Requested record unavailable",
                409: "Operation conflicts with current state",
                422: "Headless PM rejected the request",
            }.get(status, "Headless PM request failed")
            return f"HTTP {status}: {detail}"
        if isinstance(error, httpx.RequestError):
            return "Headless PM API unavailable"
        return "Invalid Headless PM API response"

    async def list_tools(self) -> list[types.Tool]:
        try:
            principal = await ScopedClient(self.http, self._credential()).identity()
        except Exception as error:
            raise McpError(types.ErrorData(code=-32000, message=self._failure(error))) from None
        return [
            types.Tool(name=name, description=spec.description, inputSchema=spec.arguments.model_json_schema())
            for name, spec in TOOLS.items() if principal.responsibilities.intersection(spec.roles)
        ]

    async def call_tool(self, request: types.CallToolRequest) -> types.ServerResult:
        try:
            result = await self._execute(request.params.name, request.params.arguments or {})
        except Exception as error:
            message = self._failure(error)
        else:
            if not isinstance(result, str):
                content = [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]
                return types.ServerResult(types.CallToolResult(content=content, structuredContent=result))
            message = result
        return types.ServerResult(types.CallToolResult(
            content=[types.TextContent(type="text", text=message)], isError=True,
        ))

    async def _execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | str:
        credential = self._credential()
        client = ScopedClient(self.http, credential)
        principal = await client.identity()
        spec = TOOLS.get(name)
        if spec is None:
            return "Unknown tool"
        if not principal.responsibilities.intersection(spec.roles):
            return "HTTP 403: Operation denied for this role"
        try:
            params = dict(spec.arguments.model_validate(arguments))
        except ValidationError:
            return "Invalid tool arguments. Check the tool input schema."

        now = datetime.now(timezone.utc)
        for expired in [key for key, (_, deadline) in self.claims.items() if deadline <= now]:
            del self.claims[expired]
        key = (sha256(credential.get_secret_value().encode()).digest(), params.get("assignment_id", ""))
        if spec.uses_claim:
            claim = self.claims.get(key)
            if claim is None:
                return "HTTP 409: No active or recent claim in this MCP process"
            params["token"] = claim[0]

        result = await spec.operation(client, **params)
        if isinstance(result, AssignmentClaim):
            self.claims[key] = (result.token, result.context.expires_at + RETRY_WINDOW)
            result = result.context
        elif spec.uses_claim and getattr(result, "expires_at", None) is not None:
            token, deadline = self.claims.get(key, (params["token"], now))
            self.claims[key] = (token, max(deadline, result.expires_at + RETRY_WINDOW))
        data = to_jsonable_python(result, exclude_none=True)
        return data if isinstance(data, dict) else {"items": data}


def streamable_app(api_url: str) -> Starlette:
    """Serve stateless MCP requests using each request's v2 credential."""
    http = httpx.AsyncClient(base_url=api_url, trust_env=False, timeout=10.0)
    manager = StreamableHTTPSessionManager(
        app=ScopedMCP(http).server, stateless=True, json_response=True,
        security_settings=TransportSecuritySettings(
            allowed_hosts=["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*"],
        ),
    )

    @asynccontextmanager
    async def lifespan(_app):
        async with http, manager.run():
            yield

    return Starlette(routes=[Mount("/mcp", app=manager.handle_request)], lifespan=lifespan)


async def serve_stdio(api_url: str, credential: str) -> None:
    async with httpx.AsyncClient(base_url=api_url, trust_env=False, timeout=10.0) as http:
        adapter = ScopedMCP(http, credential)
        async with stdio_server() as (reader, writer):
            await adapter.server.run(reader, writer, adapter.server.create_initialization_options())
