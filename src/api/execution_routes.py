"""Role-scoped execution reporting and PM task history."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlmodel import Session

from src.api.identity_routes import get_principal
from src.models.database import get_session
from src.models.task_planning import TaskPlan
from src.services.assignment import AssignmentID, AssignmentToken, report_dispatch_execution, report_worker_execution
from src.services.execution import DispatchReport, ExecutionView, ReportView, WorkerReport, task_executions
from src.services.identity_service import Principal
from src.services.orchestrator_inventory import SessionID
from src.services.task_planning import require_pm


router = APIRouter(prefix="/api/v2", tags=["Execution history"])
CredentialPrincipal = Annotated[Principal, Depends(get_principal)]
WriteSession = Annotated[Session, Depends(get_session, use_cache=False)]


@router.post("/orchestrator/sessions/{session_id}/runs/{run_id}/execution")
def post_dispatch_report(session_id: SessionID, run_id: SessionID, request: DispatchReport,
                         principal: CredentialPrincipal, session: WriteSession) -> ReportView:
    return report_dispatch_execution(session, principal, session_id, run_id, request)


@router.post("/assignments/{assignment_id}/execution")
def post_worker_report(
    assignment_id: AssignmentID, request: WorkerReport, principal: CredentialPrincipal, session: WriteSession,
    token: Annotated[AssignmentToken, Header(alias="X-Assignment-Token")],
) -> ReportView:
    return report_worker_execution(session, principal, assignment_id, token, request)


@router.get("/tasks/{task_id}/executions")
def get_task_executions(task_id: int, principal: CredentialPrincipal,
                        session: Annotated[Session, Depends(get_session)]) -> list[ExecutionView]:
    require_pm(principal)
    if session.get(TaskPlan, task_id) is None:
        raise HTTPException(404, "Task plan not found")
    return task_executions(session, task_id)
