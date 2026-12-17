"""Authoritative developer and QA handoffs and their task history."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlmodel import Session

from src.api.identity_routes import get_principal
from src.models.database import get_session
from src.models.task_planning import TaskPlan
from src.services.assignment import AssignmentID, AssignmentToken, complete_assignment, review_assignment
from src.services.identity_service import Principal
from src.services.submission import (
    ReviewInput, ReviewView, SubmissionHistoryEntry, SubmissionInput, SubmissionView, task_submissions,
)
from src.services.task_planning import require_pm


router = APIRouter(prefix="/api/v2", tags=["Submissions"])
CredentialPrincipal = Annotated[Principal, Depends(get_principal)]
WriteSession = Annotated[Session, Depends(get_session, use_cache=False)]
TokenHeader = Annotated[AssignmentToken, Header(alias="X-Assignment-Token")]


@router.post("/assignments/{assignment_id}/complete")
def post_submission(
    assignment_id: AssignmentID, request: SubmissionInput, token: TokenHeader,
    principal: CredentialPrincipal, session: WriteSession,
) -> SubmissionView:
    return complete_assignment(session, principal, assignment_id, token, request)


@router.post("/assignments/{assignment_id}/review")
def post_review(
    assignment_id: AssignmentID, request: ReviewInput, token: TokenHeader,
    principal: CredentialPrincipal, session: WriteSession,
) -> ReviewView:
    return review_assignment(session, principal, assignment_id, token, request)


@router.get("/tasks/{task_id}/submissions")
def get_submissions(
    task_id: int, principal: CredentialPrincipal, session: Annotated[Session, Depends(get_session)],
) -> list[SubmissionHistoryEntry]:
    require_pm(principal)
    if session.get(TaskPlan, task_id) is None:
        raise HTTPException(404, "Task plan not found")
    return task_submissions(session, task_id)
