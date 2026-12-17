"""Credential-scoped v2 orchestrator session endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlmodel import Session

from src.api.identity_routes import get_principal
from src.models.database import get_session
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
