"""Credential-scoped PM task planning endpoints."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from sqlmodel import Session

from src.api.identity_routes import get_principal
from src.models.database import get_session
from src.services.identity_service import Principal
from src.services.task_planning import (
    PlanInput, PlanView, PlanningAction, apply_planning_action, read_plan, save_plan,
)


router = APIRouter(prefix="/api/v2/tasks", tags=["Task planning"])
Planner = Annotated[Principal, Depends(get_principal)]
Database = Annotated[Session, Depends(get_session)]


@router.get("/{task_id}/plan")
def get_plan(task_id: int, principal: Planner, session: Database) -> PlanView:
    return read_plan(session, principal, task_id)


@router.put("/{task_id}/plan")
def put_plan(task_id: int, request: PlanInput, principal: Planner, session: Database) -> PlanView:
    return save_plan(session, principal, task_id, request)


@router.post("/{task_id}/actions/{action}")
def plan_action(task_id: int, action: Literal["release", "block", "unblock"],
                request: PlanningAction, principal: Planner, session: Database) -> PlanView:
    return apply_planning_action(session, principal, task_id, action, request)
