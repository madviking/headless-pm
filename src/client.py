"""Reusable Python clients for the legacy and credential-scoped Headless PM API.

Pass a provisioned credential explicitly to ScopedClient. The caller owns the
HTTP client, including its lifecycle and transport configuration.
"""

from dataclasses import dataclass, field
from typing import Literal, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, SecretStr, TypeAdapter

# The legacy helper also runs as a standalone script with only requests.
from agents.client.headless_pm_client import HeadlessPMClient as HeadlessPMClient
from src.api.assignment_context_routes import AssignmentContextResponse, TaskContextResponse
from src.models.identity import Responsibility
from src.services.assignment import (
    DispatchResult, ProgressInput, ProgressReceipt, RecoveryEntry, RecoveryInput,
    RecoveryReceipt, ReserveInput, SavedCheckpoint, WorkerAction,
)
from src.services.execution import DispatchReport, ExecutionView, ReportView, WorkerReport
from src.services.identity_service import Principal
from src.services.orchestrator_inventory import InventoryInput, InventoryView, ModelMatches
from src.services.submission import (
    ReviewInput, ReviewView, SubmissionHistoryEntry, SubmissionInput, SubmissionView,
)
from src.services.task_planning import ModelStage, PlanInput, PlanView, PlanningAction


T = TypeVar("T")
_ASSIGNMENT_TOKEN = "X-Assignment-Token"


@dataclass(frozen=True)
class AssignmentClaim:
    """A claim response with its lease credential kept out of its representation."""

    context: AssignmentContextResponse
    token: SecretStr = field(repr=False)


def _segment(value: str) -> str:
    if value in ("", ".", ".."):
        raise ValueError("Expected a nonempty API path segment")
    return quote(value, safe="")


class ScopedClient:
    """Async client using one credential for identity, planning and work.

    HTTP failures raise httpx.HTTPStatusError with the original response.
    Transport and response decoding failures also propagate to the caller.
    Idle dispatch is a successful, typed IdleAssignment result.
    """

    def __init__(self, http: httpx.AsyncClient, api_key: str | SecretStr):
        self._http = http
        self._api_key = SecretStr(api_key) if isinstance(api_key, str) else api_key

    async def _request(
        self,
        method: str,
        path: str,
        *,
        body: BaseModel | None = None,
        params: dict[str, str] | None = None,
        token: SecretStr | None = None,
    ) -> httpx.Response:
        headers = {"X-API-Key": self._api_key.get_secret_value()}
        if token is not None:
            headers[_ASSIGNMENT_TOKEN] = token.get_secret_value()
        response = await self._http.request(
            method,
            f"/api/v2{path}",
            headers=headers,
            json=body.model_dump(mode="json", exclude_unset=True) if body is not None else None,
            params=params,
            follow_redirects=False,
        )
        return response.raise_for_status()

    async def _read(self, path: str, result: type[T], *, params: dict[str, str] | None = None) -> T:
        response = await self._request("GET", path, params=params)
        return TypeAdapter(result).validate_json(response.content)

    async def _write(
        self,
        method: str,
        path: str,
        body: BaseModel,
        result: type[T],
        *,
        token: SecretStr | None = None,
    ) -> T:
        response = await self._request(method, path, body=body, token=token)
        return TypeAdapter(result).validate_json(response.content)

    async def identity(self) -> Principal:
        return await self._read("/identity", Principal)

    async def get_plan(self, task_id: int) -> PlanView:
        return await self._read(f"/tasks/{task_id}/plan", PlanView)

    async def save_plan(self, task_id: int, plan: PlanInput) -> PlanView:
        return await self._write("PUT", f"/tasks/{task_id}/plan", plan, PlanView)

    async def plan_action(
        self, task_id: int, action: Literal["release", "block", "unblock"], request: PlanningAction,
    ) -> PlanView:
        return await self._write("POST", f"/tasks/{task_id}/actions/{_segment(action)}", request, PlanView)

    async def task_context(self, task_id: int, responsibility: Responsibility) -> TaskContextResponse:
        return await self._read(
            f"/tasks/{task_id}/context", TaskContextResponse, params={"responsibility": responsibility.value},
        )

    async def register_inventory(self, session_id: str, inventory: InventoryInput) -> InventoryView:
        return await self._write(
            "PUT", f"/orchestrator/sessions/{_segment(session_id)}", inventory, InventoryView,
        )

    async def list_inventories(self) -> list[InventoryView]:
        return await self._read("/orchestrator/sessions", list[InventoryView])

    async def model_matches(self, session_id: str, task_id: int, responsibility: ModelStage) -> ModelMatches:
        return await self._read(
            f"/orchestrator/sessions/{_segment(session_id)}/tasks/{task_id}/models",
            ModelMatches, params={"responsibility": responsibility},
        )

    async def reserve_assignment(self, session_id: str, request: ReserveInput) -> DispatchResult:
        response = await self._request(
            "POST", f"/orchestrator/sessions/{_segment(session_id)}/assignments", body=request,
        )
        return TypeAdapter(DispatchResult).validate_json(response.content)

    async def claim_assignment(self, assignment_id: str) -> AssignmentClaim:
        response = await self._request("POST", f"/assignments/{_segment(assignment_id)}/claim")
        return AssignmentClaim(
            AssignmentContextResponse.model_validate_json(response.content),
            SecretStr(response.headers[_ASSIGNMENT_TOKEN]),
        )

    async def assignment_context(self, assignment_id: str) -> AssignmentContextResponse:
        return await self._read(f"/assignments/{_segment(assignment_id)}/context", AssignmentContextResponse)

    async def assignment_progress(
        self, assignment_id: str, token: SecretStr, action: WorkerAction, request: ProgressInput,
    ) -> ProgressReceipt:
        return await self._write(
            "POST", f"/assignments/{_segment(assignment_id)}/actions/{_segment(action)}",
            request, ProgressReceipt, token=token,
        )

    async def list_recovery(self, session_id: str) -> list[RecoveryEntry]:
        return await self._read(f"/orchestrator/sessions/{_segment(session_id)}/recovery", list[RecoveryEntry])

    async def reconcile_assignment(
        self, session_id: str, assignment_id: str, request: RecoveryInput,
    ) -> RecoveryReceipt:
        return await self._write(
            "POST", f"/orchestrator/sessions/{_segment(session_id)}/recovery/{_segment(assignment_id)}",
            request, RecoveryReceipt,
        )

    async def recovery_checkpoint(self, task_id: int, responsibility: ModelStage) -> SavedCheckpoint:
        return await self._read(
            f"/tasks/{task_id}/recovery", SavedCheckpoint, params={"responsibility": responsibility},
        )

    async def complete_assignment(
        self, assignment_id: str, token: SecretStr, request: SubmissionInput,
    ) -> SubmissionView:
        return await self._write(
            "POST", f"/assignments/{_segment(assignment_id)}/complete", request, SubmissionView, token=token,
        )

    async def review_assignment(self, assignment_id: str, token: SecretStr, request: ReviewInput) -> ReviewView:
        return await self._write(
            "POST", f"/assignments/{_segment(assignment_id)}/review", request, ReviewView, token=token,
        )

    async def task_submissions(self, task_id: int) -> list[SubmissionHistoryEntry]:
        return await self._read(f"/tasks/{task_id}/submissions", list[SubmissionHistoryEntry])

    async def report_dispatch(
        self, session_id: str, run_id: str, report: DispatchReport,
    ) -> ReportView:
        return await self._write(
            "POST", f"/orchestrator/sessions/{_segment(session_id)}/runs/{_segment(run_id)}/execution",
            report, ReportView,
        )

    async def report_worker(
        self, assignment_id: str, token: SecretStr, report: WorkerReport,
    ) -> ReportView:
        return await self._write(
            "POST", f"/assignments/{_segment(assignment_id)}/execution", report, ReportView, token=token,
        )

    async def task_executions(self, task_id: int) -> list[ExecutionView]:
        return await self._read(f"/tasks/{task_id}/executions", list[ExecutionView])
