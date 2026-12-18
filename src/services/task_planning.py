"""Authorize and apply planning actions in the same transaction."""

from datetime import datetime, timezone
from enum import Enum
import os
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, field_validator
from sqlalchemy import update
from sqlmodel import Session, select

from src.models.assignment import AssignmentHold
from src.models.assignment_context import TaskContextPolicy
from src.models.enums import TaskStatus
from src.models.identity import Responsibility
from src.models.models import Changelog, Task
from src.models.task_planning import TaskModelRequirements, TaskPlan, TaskPrerequisite, TaskProofRequest
from src.services.execution import PlanningExecution, record_planning_execution
from src.services.identity_service import Principal


VERIFIED = {TaskStatus.QA_DONE, TaskStatus.DOCUMENTATION_DONE, TaskStatus.COMMITTED}
PLANNING_STAGES = {TaskStatus.PENDING, TaskStatus.CREATED}


def managed_task():
    return select(TaskPlan.task_id).where(TaskPlan.task_id == Task.id).exists()


def lock_task_rows(session: Session, condition) -> list[Task]:
    # Acquire the write lock before reading policy. SQLite serializes writers and
    # MySQL locks the matched task rows. Use a current read on MySQL.
    session.execute(update(Task).where(condition).values(id=Task.id))
    return list(session.exec(
        select(Task).where(condition).with_for_update().execution_options(populate_existing=True)
    ))


def restrict_legacy_writes(session: Session, condition) -> list[Task]:
    tasks = lock_task_rows(session, condition)
    if not tasks:
        return tasks
    ids = [task.id for task in tasks]
    if session.exec(select(TaskPlan.task_id).where(TaskPlan.task_id.in_(ids)).with_for_update()).first() is not None:
        raise HTTPException(409, "Use credential-scoped actions for this v2 task")
    if session.exec(
        select(TaskPrerequisite.task_id).where(TaskPrerequisite.prerequisite_id.in_(ids)).with_for_update()
    ).first() is not None:
        raise HTTPException(409, "A v2 task depends on this verified prerequisite")
    return tasks


class ModelCapability(str, Enum):
    STANDARD = "standard"
    ADVANCED = "advanced"


ModelStage = Literal["developer", "qa"]
PlanningTransition = Literal["release", "block", "unblock"]
PLANNING_TRANSITIONS: tuple[PlanningTransition, ...] = ("release", "block", "unblock")


class ModelRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minimum_capability: ModelCapability
    reasoning_effort: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


ModelRequirements = dict[ModelStage, ModelRequirement]
_requirements_adapter = TypeAdapter(ModelRequirements)


def model_capability_enabled() -> bool:
    return os.getenv("MODEL_CAPABILITY_ENABLED", "true").strip().lower() != "false"


def read_model_requirements(session: Session, task_id: int, *, for_update: bool = False) -> ModelRequirements:
    row = session.get(TaskModelRequirements, task_id, with_for_update=for_update)
    return _requirements_adapter.validate_python(row.stages) if row else {}


def proofs_enabled() -> bool:
    return os.getenv("PROOFS_ENABLED", "true").strip().lower() != "false"


def read_proof_request(session: Session, task_id: int, *, for_update: bool = False) -> str | None:
    row = session.get(TaskProofRequest, task_id, with_for_update=for_update)
    return row.request if row else None


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=0, strict=True)
    priority: int = Field(ge=0, le=100, strict=True)
    prerequisites: list[Annotated[int, Field(gt=0, strict=True)]] = Field(default_factory=list)
    model_requirements: ModelRequirements | None = None
    proof_request: str | None = None
    execution: PlanningExecution | None = None

    @field_validator("proof_request")
    @classmethod
    def normalize_empty_request(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None


class PlanningAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(gt=0, strict=True)
    notes: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    execution: PlanningExecution | None = None


class PlanView(BaseModel):
    task_id: int
    status: TaskStatus
    revision: int
    priority: int
    prerequisites: list[int]
    blocker: str | None
    model_requirements: ModelRequirements
    proof_request: str | None


def require_pm(principal: Principal) -> None:
    if Responsibility.PM not in principal.responsibilities:
        raise HTTPException(403, "PM responsibility required")


def _can_plan(task: Task, *, allow_review: bool = False) -> bool:
    return (task.locked_by_id is None and
            (task.status in PLANNING_STAGES or (allow_review and task.status == TaskStatus.DEV_DONE)))


def _task_for_write(session: Session, task_id: int, *, allow_review: bool = False) -> Task:
    tasks = lock_task_rows(session, Task.id == task_id)
    if not tasks:
        raise HTTPException(404, "Task not found")
    task = tasks[0]
    if (not _can_plan(task, allow_review=allow_review)
            or session.get(AssignmentHold, task_id, with_for_update=True) is not None):
        raise HTTPException(409, "Task is outside the unclaimed planning stages")
    return task


def _prerequisites(session: Session, task_id: int) -> list[int]:
    statement = select(TaskPrerequisite.prerequisite_id).where(TaskPrerequisite.task_id == task_id)
    return list(session.exec(statement.order_by(TaskPrerequisite.prerequisite_id).with_for_update()))


def _finish(session: Session, principal: Principal, task: Task, plan: TaskPlan,
            previous: TaskStatus, prerequisites: list[int], notes: str,
            execution: PlanningExecution | None) -> PlanView:
    result = PlanView(task_id=task.id, status=task.status, revision=plan.revision,
                      priority=plan.priority, prerequisites=prerequisites, blocker=plan.blocker,
                      model_requirements=read_model_requirements(session, task.id, for_update=True),
                      proof_request=read_proof_request(session, task.id, for_update=True))
    task.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.add(Changelog(task_id=task.id, old_status=previous, new_status=task.status,
                          changed_by=f"v2:{principal.identity_id}", notes=notes))
    record_planning_execution(session, task.id, principal.identity_id, plan.revision, task.updated_at, notes, execution)
    session.commit()
    return result


def read_plan(session: Session, principal: Principal, task_id: int) -> PlanView:
    require_pm(principal)
    plan = session.get(TaskPlan, task_id)
    if plan is None:
        raise HTTPException(404, "Task plan not found")
    prerequisites = list(session.exec(select(TaskPrerequisite.prerequisite_id).where(
        TaskPrerequisite.task_id == task_id
    ).order_by(TaskPrerequisite.prerequisite_id)))
    return PlanView(task_id=task_id, status=session.get(Task, task_id).status,
                    revision=plan.revision, priority=plan.priority,
                    prerequisites=prerequisites, blocker=plan.blocker,
                    model_requirements=read_model_requirements(session, task_id),
                    proof_request=read_proof_request(session, task_id))


def save_plan(session: Session, principal: Principal, task_id: int, request: PlanInput) -> PlanView:
    require_pm(principal)
    task = _task_for_write(session, task_id)
    plan = session.get(TaskPlan, task_id, with_for_update=True)
    if request.revision != (plan.revision if plan else 0):
        raise HTTPException(409, "Task plan revision changed")
    if task.status != TaskStatus.PENDING and (
        plan is None or sorted(request.prerequisites) != _prerequisites(session, task_id)
    ):
        raise HTTPException(409, "Only pending tasks can adopt v2 planning or change prerequisites")
    if task.status != TaskStatus.PENDING and request.model_requirements is not None:
        if request.model_requirements != read_model_requirements(session, task_id, for_update=True):
            raise HTTPException(409, "Only pending tasks can change model requirements")
    if "proof_request" in request.model_fields_set and task.status != TaskStatus.PENDING:
        if request.proof_request != read_proof_request(session, task_id, for_update=True):
            raise HTTPException(409, "Only pending tasks can change the proof request")

    prerequisites = sorted(set(request.prerequisites))
    if len(prerequisites) != len(request.prerequisites):
        raise HTTPException(422, "Duplicate prerequisites")
    if task_id in prerequisites:
        raise HTTPException(422, "A task cannot depend on itself")
    if prerequisites and task.status == TaskStatus.PENDING:
        direct = lock_task_rows(session, Task.id.in_(prerequisites))
        if {item.id for item in direct} != set(prerequisites):
            raise HTTPException(422, "Prerequisite task does not exist")
        if any(item.status not in VERIFIED and session.get(TaskPlan, item.id, with_for_update=True) is None
               for item in direct):
            raise HTTPException(422, "Prerequisites must be planned in v2 or already verified")
        seen = set()
        remaining = list(prerequisites)
        while remaining:
            candidate = remaining.pop()
            if candidate == task_id:
                raise HTTPException(422, "Prerequisites form a cycle")
            if candidate not in seen:
                seen.add(candidate)
                remaining.extend(_prerequisites(session, candidate))

    if plan is None:
        plan = TaskPlan(task_id=task_id, priority=request.priority)
        session.add(plan)
        session.flush()
    else:
        plan.priority = request.priority
        plan.revision += 1
    existing = set(_prerequisites(session, task_id))
    for prerequisite in existing - set(prerequisites):
        session.delete(session.get(TaskPrerequisite, (task_id, prerequisite)))
    for prerequisite in set(prerequisites) - existing:
        session.add(TaskPrerequisite(task_id=task_id, prerequisite_id=prerequisite))
    notes = f"Plan revision {plan.revision} · priority {plan.priority} · prerequisites {prerequisites}"
    if request.model_requirements is not None and task.status == TaskStatus.PENDING:
        stages = _requirements_adapter.dump_python(request.model_requirements, mode="json")
        existing_requirements = session.get(TaskModelRequirements, task_id, with_for_update=True)
        if existing_requirements is not None:
            existing_requirements.stages = stages
        elif stages:
            session.add(TaskModelRequirements(task_id=task_id, stages=stages))
            session.flush()
        notes += f" · model requirements {stages}"
    if "proof_request" in request.model_fields_set and task.status == TaskStatus.PENDING:
        proof = session.get(TaskProofRequest, task_id, with_for_update=True)
        if proof and request.proof_request is None:
            session.delete(proof)
            notes += " · proof request cleared"
        elif proof and proof.request != request.proof_request:
            proof.request = request.proof_request
            notes += " · proof request updated"
        elif proof is None and request.proof_request is not None:
            session.add(TaskProofRequest(task_id=task_id, request=request.proof_request))
            notes += " · proof request set"
        session.flush()
    return _finish(session, principal, task, plan, task.status, prerequisites, notes, request.execution)


def _planning_conflict(session: Session, task: Task, plan: TaskPlan, prerequisites: list[int],
                       action: PlanningTransition, *, for_update: bool = False) -> str | None:
    if action == "block":
        return "Task is already blocked" if plan.blocker is not None else None
    if action == "unblock":
        return "Task is already unblocked" if plan.blocker is None else None

    if plan.blocker is not None or task.status != TaskStatus.PENDING:
        return "Only an unblocked pending task can be released"
    policy = session.get(TaskContextPolicy, (task.id, Responsibility.DEVELOPER), with_for_update=for_update)
    if not (task.title.strip() and task.description.strip() and task.branch.strip() and
            policy and policy.acceptance_criteria and all(text.strip() for text in policy.acceptance_criteria)):
        return "Release requires a title, description, branch and developer acceptance criteria"
    if prerequisites:
        condition = Task.id.in_(prerequisites)
        dependencies = (lock_task_rows(session, condition) if for_update
                        else list(session.exec(select(Task).where(condition))))
        if len(dependencies) != len(prerequisites) or any(dep.status not in VERIFIED for dep in dependencies):
            return "Release requires verified prerequisites"
    if proofs_enabled() and not (read_proof_request(session, task.id, for_update=for_update) or "").strip():
        return "Release requires a nonblank proof request"
    return None


def allowed_planning_actions(session: Session, principal: Principal, task: Task, plan: TaskPlan,
                             prerequisites: list[int]) -> list[PlanningTransition]:
    require_pm(principal)
    if session.get(AssignmentHold, task.id) is not None:
        return []
    return [
        action for action in PLANNING_TRANSITIONS
        if _can_plan(task, allow_review=action == "unblock")
        and _planning_conflict(session, task, plan, prerequisites, action) is None
    ]


def apply_planning_action(session: Session, principal: Principal, task_id: int,
                          action: PlanningTransition, request: PlanningAction) -> PlanView:
    require_pm(principal)
    task = _task_for_write(session, task_id, allow_review=action == "unblock")
    plan = session.get(TaskPlan, task_id, with_for_update=True)
    if plan is None or plan.revision != request.revision:
        raise HTTPException(409, "Current task plan revision required")
    previous = task.status
    prerequisites = _prerequisites(session, task_id)
    conflict = _planning_conflict(session, task, plan, prerequisites, action, for_update=True)
    if conflict:
        raise HTTPException(409, conflict)
    if action == "release":
        task.status = TaskStatus.CREATED
    elif action == "block":
        plan.blocker = request.notes
    else:
        plan.blocker = None
    plan.revision += 1
    return _finish(session, principal, task, plan, previous, prerequisites,
                   f"{action.capitalize()} · {request.notes}", request.execution)
