"""Dedicated read-only routes for scoped v2 dashboard operators."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlmodel import Session, select

from src.api.identity_routes import get_principal
from src.api.schemas import EpicResponse
from src.api.public_routes import get_public_context
from src.models.assignment_context import RoleInstructions, TaskContextPolicy
from src.models.database import get_session
from src.models.enums import AgentRole, TaskStatus
from src.models.identity import IdentityResponsibility as Role, Responsibility
from src.models.models import Agent, Task
from src.models.task_planning import TaskPlan
from src.services import orchestrator_inventory
from src.services.agent_activity import (
    AgentActivity, DEFAULT_ACTIVITY_LIMIT, MAX_ACTIVITY_LIMIT, read_agent_activity,
)
from src.services.dashboard_health import DashboardHealth, read_dashboard_health
from src.services.dashboard_task_detail import TaskDetail, read_file_proof, read_task_detail
from src.services.epic_feature_service import list_epics
from src.services.identity_service import Principal
from src.services.model_performance import ModelPerformance, read_model_performance
from src.services.task_planning import (
    ModelRequirements, PlanningTransition, allowed_planning_actions, model_capability_enabled, proofs_enabled, read_plan,
)


router = APIRouter(prefix="/api/v2/dashboard", tags=["Dashboard"])


class DashboardProject(BaseModel):
    name: str
    model_capability_enabled: bool
    proofs_enabled: bool


class DashboardInstruction(BaseModel):
    responsibility: Responsibility
    version: int
    text: str


class DashboardTaskSummary(BaseModel):
    id: int
    title: str
    status: TaskStatus


class DashboardRegistration(BaseModel):
    agent_id: str
    role: AgentRole


class DashboardBoardSummary(BaseModel):
    observed_at: datetime
    tasks: list[DashboardTaskSummary]
    registrations: list[DashboardRegistration]
    epics: list[EpicResponse]


class DashboardTaskPlan(BaseModel):
    task_id: int
    title: str
    status: TaskStatus
    priority: int | None = None
    revision: int | None = None
    prerequisites: list[int] | None = None
    blocker: str | None = None
    model_requirements: ModelRequirements | None = None
    proof_request: str | None = None
    instructions: list[DashboardInstruction]
    allowed_actions: list[PlanningTransition]


def _start_snapshot(session: Session) -> None:
    # SQLite's legacy transaction mode does not begin a transaction on SELECT.
    connection = session.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")


@router.get("/project")
def get_dashboard_project(
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
) -> DashboardProject:
    if len(principal.responsibilities) != 1:
        raise HTTPException(403, "One dashboard responsibility required")
    response.headers["Cache-Control"] = "private, no-store"
    return DashboardProject(
        name=get_public_context().project_name,
        model_capability_enabled=model_capability_enabled(),
        proofs_enabled=proofs_enabled(),
    )


@router.get("/board-summary")
def get_dashboard_board_summary(
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> DashboardBoardSummary:
    if principal.responsibilities != {Role.PM}:
        raise HTTPException(403, "PM responsibility required")
    _start_snapshot(session)
    observed_at = datetime.now(timezone.utc)
    tasks = session.exec(select(Task.id, Task.title, Task.status).order_by(Task.updated_at.desc(), Task.id.desc()))
    registrations = session.exec(select(Agent.agent_id, Agent.role).order_by(Agent.agent_id))
    response.headers["Cache-Control"] = "private, no-store"
    return DashboardBoardSummary(
        observed_at=observed_at,
        tasks=[DashboardTaskSummary(id=id_, title=title, status=status) for id_, title, status in tasks],
        registrations=[DashboardRegistration(agent_id=agent_id, role=role) for agent_id, role in registrations],
        epics=list_epics(session),
    )


@router.get("/tasks/{task_id}/plan")
def get_dashboard_plan(
    task_id: int,
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> DashboardTaskPlan:
    if principal.responsibilities != {Role.PM}:
        raise HTTPException(403, "PM responsibility required")
    _start_snapshot(session)
    task = session.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    instructions = session.exec(
        select(RoleInstructions).join(
            TaskContextPolicy,
            (TaskContextPolicy.responsibility == RoleInstructions.responsibility)
            & (TaskContextPolicy.instruction_version == RoleInstructions.version),
        ).where(TaskContextPolicy.task_id == task_id).order_by(RoleInstructions.responsibility)
    )
    plan = session.get(TaskPlan, task_id)
    saved = read_plan(session, principal, task_id) if plan else None
    allowed = allowed_planning_actions(session, principal, task, plan, saved.prerequisites) if saved and plan else []
    response.headers["Cache-Control"] = "private, no-store"
    return DashboardTaskPlan(title=task.title, allowed_actions=allowed, instructions=[
        DashboardInstruction(responsibility=row.responsibility, version=row.version, text=row.instructions)
        for row in instructions
    ], **(saved.model_dump() if saved else {"task_id": task_id, "status": task.status}))


@router.get("/agent-activity")
def get_agent_activity(
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
    limit: Annotated[int, Query(ge=1, le=MAX_ACTIVITY_LIMIT)] = DEFAULT_ACTIVITY_LIMIT,
) -> AgentActivity:
    if principal.responsibilities == {Role.PM}:
        owner = None
    elif principal.responsibilities == {Role.ORCHESTRATOR}:
        owner = principal.identity_id
    else:
        raise HTTPException(403, "PM or orchestrator responsibility required")

    _start_snapshot(session)
    response.headers["Cache-Control"] = "private, no-store"
    return read_agent_activity(session, orchestrator_inventory._utcnow(), owner, limit)


@router.get("/model-performance")
def get_model_performance(
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> ModelPerformance:
    if principal.responsibilities != {Role.PM}:
        raise HTTPException(403, "PM responsibility required")
    response.headers["Cache-Control"] = "private, no-store"
    return read_model_performance(session)


@router.get("/health")
def get_dashboard_health(
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> DashboardHealth:
    if principal.responsibilities != {Role.PM}:
        raise HTTPException(403, "PM responsibility required")
    response.headers["Cache-Control"] = "private, no-store"
    return read_dashboard_health(session, orchestrator_inventory._utcnow())


@router.get("/tasks/{task_id}/detail")
def get_dashboard_task_detail(
    task_id: int,
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> TaskDetail:
    if principal.responsibilities != {Role.PM}:
        raise HTTPException(403, "PM responsibility required")
    _start_snapshot(session)
    task = session.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    response.headers["Cache-Control"] = "private, no-store"
    return read_task_detail(session, task, orchestrator_inventory._utcnow())


@router.get("/tasks/{task_id}/submissions/{submission_id}/proof")
def get_dashboard_task_proof(
    task_id: int,
    submission_id: int,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session)],
) -> Response:
    if principal.responsibilities != {Role.PM}:
        raise HTTPException(403, "PM responsibility required")
    data = read_file_proof(session, task_id, submission_id)
    if data is None:
        raise HTTPException(404, "Proof file unavailable")
    headers = {
        "Cache-Control": "private, no-store",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
    }
    try:
        data.decode("utf-8")
        text = b"\x00" not in data
    except UnicodeDecodeError:
        text = False
    if not text:
        headers["Content-Disposition"] = 'attachment; filename="submission-proof"'
    return Response(data, headers=headers, media_type="text/plain" if text else "application/octet-stream")
