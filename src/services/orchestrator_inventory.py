"""Register and read inventories for an authenticated orchestrator."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlmodel import Session, select

from src.models.identity import Identity, IdentityResponsibility, Responsibility
from src.models.orchestrator import OrchestratorSession
from src.models.task_planning import TaskPlan
from src.services.assignment_context import ready_task_context
from src.services.identity_service import Principal, lock_identity
from src.services.task_planning import (
    ModelCapability, ModelRequirement, ModelStage, model_capability_enabled, read_model_requirements,
)


INVENTORY_TTL = timedelta(minutes=5)
SessionID = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9._-]+$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
MappingValue = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
CAPABILITY_RANK = {ModelCapability.STANDARD: 0, ModelCapability.ADVANCED: 1}


class LaunchableModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: Label
    capability: MappingValue
    reasoning_efforts: list[MappingValue]

    @field_validator("reasoning_efforts")
    @classmethod
    def unique_efforts(cls, efforts: list[str]) -> list[str]:
        if len(set(efforts)) != len(efforts):
            raise ValueError("Reasoning efforts must be unique for a model")
        return efforts


class InventoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: Label
    provider: Label
    available_concurrency: int = Field(ge=0, le=2_147_483_647, strict=True)
    models: list[LaunchableModel]

    @field_validator("models")
    @classmethod
    def unique_models(cls, models: list[LaunchableModel]) -> list[LaunchableModel]:
        if len({model.model_id for model in models}) != len(models):
            raise ValueError("Model IDs must be unique within a session")
        return models


class InventoryView(InventoryInput):
    session_id: SessionID
    refreshed_at: datetime
    expires_at: datetime


class ModelMatches(BaseModel):
    task_id: int
    responsibility: ModelStage
    session_id: SessionID
    status: Literal["matched", "no_match"]
    reason: Literal["inventory_unavailable", "no_available_slots", "no_models", "requirements_unmet"] | None = None
    model_requirement: ModelRequirement | None = None
    models: list[LaunchableModel] = Field(default_factory=list)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _inventory_view(inventory: OrchestratorSession) -> InventoryView:
    refreshed_at = inventory.refreshed_at.replace(tzinfo=timezone.utc)
    return InventoryView(
        session_id=inventory.session_id,
        host=inventory.host,
        provider=inventory.provider,
        available_concurrency=inventory.available_concurrency,
        models=[LaunchableModel.model_validate(model) for model in inventory.models],
        refreshed_at=refreshed_at,
        expires_at=refreshed_at + INVENTORY_TTL,
    )


def _require_orchestrator(principal: Principal) -> None:
    if IdentityResponsibility.ORCHESTRATOR not in principal.responsibilities:
        raise HTTPException(403, "Orchestrator responsibility required")


def compatible_models(
    inventory: OrchestratorSession, requirement: ModelRequirement | None,
) -> list[LaunchableModel]:
    models = [LaunchableModel.model_validate(model) for model in inventory.models]
    if requirement is None:
        return models
    minimum_rank = CAPABILITY_RANK[requirement.minimum_capability]
    return [
        model for model in models
        if CAPABILITY_RANK.get(model.capability, -1) >= minimum_rank
        and requirement.reasoning_effort in model.reasoning_efforts
    ]


def register_inventory(
    session: Session, principal: Principal, session_id: str, request: InventoryInput,
) -> InventoryView:
    _require_orchestrator(principal)
    lock_identity(session, Identity.id == principal.identity_id)
    # Hash the exact identifier so MySQL collation cannot alias sessions.
    session_key = sha256(session_id.encode("utf-8")).hexdigest()
    inventory = session.get(OrchestratorSession, (principal.identity_id, session_key), with_for_update=True)
    refreshed_at = _utcnow()
    models = [model.model_dump() for model in request.models]
    if inventory is None:
        inventory = OrchestratorSession(
            identity_id=principal.identity_id,
            session_key=session_key,
            session_id=session_id,
            host=request.host,
            provider=request.provider,
            available_concurrency=request.available_concurrency,
            models=models,
            refreshed_at=refreshed_at,
        )
        session.add(inventory)
    else:
        inventory.host = request.host
        inventory.provider = request.provider
        inventory.available_concurrency = request.available_concurrency
        inventory.models = models
        inventory.refreshed_at = refreshed_at
    result = _inventory_view(inventory)
    session.commit()
    return result


def _active_inventories(principal: Principal):
    _require_orchestrator(principal)
    return select(OrchestratorSession).where(
        OrchestratorSession.identity_id == principal.identity_id,
        OrchestratorSession.refreshed_at > _utcnow() - INVENTORY_TTL,
    )


def list_inventories(session: Session, principal: Principal) -> list[InventoryView]:
    query = _active_inventories(principal).order_by(
        OrchestratorSession.refreshed_at.desc(), OrchestratorSession.session_key,
    )
    return [_inventory_view(inventory) for inventory in session.exec(query)]


def match_inventory_models(
    session: Session, principal: Principal, session_id: str, task_id: int, responsibility: ModelStage,
) -> ModelMatches:
    query = _active_inventories(principal).where(
        OrchestratorSession.session_key == sha256(session_id.encode("utf-8")).hexdigest(),
    )
    if session.get(TaskPlan, task_id) is None or ready_task_context(
        session, task_id, Responsibility(responsibility),
    ) is None:
        raise HTTPException(404, "No eligible task stage")

    requirement = read_model_requirements(session, task_id).get(responsibility) if model_capability_enabled() else None
    result = ModelMatches(task_id=task_id, responsibility=responsibility, session_id=session_id,
                          status="no_match", model_requirement=requirement)
    inventory = session.exec(query).one_or_none()
    if inventory is None:
        result.reason = "inventory_unavailable"
    elif inventory.available_concurrency == 0:
        result.reason = "no_available_slots"
    elif not inventory.models:
        result.reason = "no_models"
    else:
        models = compatible_models(inventory, requirement)
        if models:
            result.status = "matched"
            result.models = models
        else:
            result.reason = "requirements_unmet"
    return result
