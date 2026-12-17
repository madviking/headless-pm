"""Read the applicable v2 context for a known task."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from src.api.identity_routes import get_principal
from src.api.public_routes import get_public_context
from src.api.schemas import ProjectContextResponse
from src.models.database import get_session
from src.models.identity import Responsibility
from src.services.assignment_context import TaskContext, match_task_context
from src.services.identity_service import Principal


router = APIRouter(prefix="/api/v2", tags=["Task context"])


class TaskContextResponse(TaskContext):
    project: ProjectContextResponse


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
