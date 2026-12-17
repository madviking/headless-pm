"""Credential-scoped v2 orchestrator session endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlmodel import Session

from src.api.identity_routes import get_principal
from src.models.database import get_session
from src.services.assignment import (
    AssignmentID, DispatchResult, RecoveryEntry, RecoveryInput, RecoveryReceipt, ReserveInput,
    list_recovery, reconcile_assignment, reserve_assignment,
)
from src.services.identity_service import Principal
from src.services.orchestrator_inventory import (
    InventoryInput, InventoryView, ModelMatches, SessionID, list_inventories,
    match_inventory_models, register_inventory,
)
from src.services.task_planning import ModelStage


router = APIRouter(prefix="/api/v2/orchestrator/sessions", tags=["Orchestrator"])
CredentialPrincipal = Annotated[Principal, Depends(get_principal)]
Database = Annotated[Session, Depends(get_session)]


@router.put("/{session_id}")
def put_session(
    session_id: SessionID, request: InventoryInput, principal: CredentialPrincipal, session: Database,
) -> InventoryView:
    return register_inventory(session, principal, session_id, request)


@router.get("")
def get_sessions(principal: CredentialPrincipal, session: Database) -> list[InventoryView]:
    return list_inventories(session, principal)


@router.get("/{session_id}/tasks/{task_id}/models", response_model_exclude_none=True)
def get_model_matches(
    session_id: SessionID, task_id: int, responsibility: ModelStage,
    principal: CredentialPrincipal, session: Database,
) -> ModelMatches:
    return match_inventory_models(session, principal, session_id, task_id, responsibility)


@router.post("/{session_id}/assignments", response_model_exclude_none=True)
def post_reservation(
    session_id: SessionID, request: ReserveInput, principal: CredentialPrincipal,
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> DispatchResult:
    return reserve_assignment(session, principal, session_id, request)


@router.get("/{session_id}/recovery")
def get_recovery(session_id: SessionID, principal: CredentialPrincipal, session: Database) -> list[RecoveryEntry]:
    return list_recovery(session, principal, session_id)


@router.post("/{session_id}/recovery/{assignment_id}")
def post_reconciliation(
    session_id: SessionID, assignment_id: AssignmentID, request: RecoveryInput, principal: CredentialPrincipal,
    session: Annotated[Session, Depends(get_session, use_cache=False)],
) -> RecoveryReceipt:
    return reconcile_assignment(session, principal, session_id, assignment_id, request)
