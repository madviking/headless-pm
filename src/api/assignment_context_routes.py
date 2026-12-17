"""Read the applicable v2 context for a known task."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlmodel import Session

from src.api.identity_routes import get_principal
from src.api.public_routes import get_public_context
from src.api.schemas import ProjectContextResponse
from src.models.database import get_session
from src.models.identity import Responsibility
from src.services.assignment import (
    AssignmentID, AssignmentToken, ProgressInput, ProgressReceipt, SavedCheckpoint, WorkerAction,
    assignment_context, read_recovery_checkpoint, record_assignment_progress,
)
from src.services.assignment_context import TaskContext, match_task_context
from src.services.identity_service import Principal
from src.services.task_planning import ModelStage


router = APIRouter(prefix="/api/v2", tags=["Task context"])


class TaskContextResponse(TaskContext):
    project: ProjectContextResponse


class AssignmentContextResponse(TaskContextResponse):
    assignment_id: AssignmentID
    expires_at: datetime
    checkpoint: SavedCheckpoint | None = None


@router.get("/tasks/{task_id}/context", response_model_exclude_none=True)
def read_task_context(
    task_id: int,
    responsibility: Responsibility,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session)],
) -> TaskContextResponse:
    context = match_task_context(session, task_id, responsibility, principal)
    if context is None:
        raise HTTPException(status_code=404, detail="No eligible task context")
    return TaskContextResponse(**context.model_dump(), project=get_public_context())


@router.post("/assignments/{assignment_id}/claim", response_model_exclude_none=True)
def claim_assignment(
    assignment_id: AssignmentID,
    response: Response,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> AssignmentContextResponse:
    context, expires_at, checkpoint, token = assignment_context(session, principal, assignment_id, claim=True)
    result = AssignmentContextResponse(
        **context.model_dump(), project=get_public_context(), assignment_id=assignment_id,
        expires_at=expires_at, checkpoint=checkpoint,
    )
    session.commit()
    response.headers["X-Assignment-Token"] = token
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/assignments/{assignment_id}/context", response_model_exclude_none=True)
def read_assignment_context(
    assignment_id: AssignmentID,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session)],
) -> AssignmentContextResponse:
    context, expires_at, checkpoint, _ = assignment_context(session, principal, assignment_id, claim=False)
    return AssignmentContextResponse(
        **context.model_dump(), project=get_public_context(), assignment_id=assignment_id,
        expires_at=expires_at, checkpoint=checkpoint,
    )


@router.post("/assignments/{assignment_id}/actions/{action}", response_model_exclude_none=True)
def post_assignment_progress(
    assignment_id: AssignmentID,
    action: WorkerAction,
    request: ProgressInput,
    token: Annotated[AssignmentToken, Header(alias="X-Assignment-Token")],
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> ProgressReceipt:
    return record_assignment_progress(session, principal, assignment_id, token, action, request)


@router.get("/tasks/{task_id}/recovery", response_model_exclude_none=True)
def get_recovery_checkpoint(
    task_id: int,
    responsibility: ModelStage,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[Session, Depends(get_session)],
) -> SavedCheckpoint:
    return read_recovery_checkpoint(session, principal, task_id, responsibility)
