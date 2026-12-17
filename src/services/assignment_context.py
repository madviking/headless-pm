"""Provision task context and read it with server-managed grants."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from src.models.assignment import AssignmentHold
from src.models.assignment_context import RoleInstructions, TaskContextPolicy
from src.models.enums import TaskStatus
from src.models.identity import Responsibility
from src.models.models import Task
from src.models.task_planning import TaskPlan
from src.services.identity_service import Principal
from src.services.submission import SubmissionHistoryEntry
from src.services.task_planning import (
    ModelRequirement, lock_task_rows, model_capability_enabled, read_model_requirements, read_proof_request,
)


ContextText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

READY_STATUS = {
    Responsibility.PM: TaskStatus.PENDING,
    Responsibility.DEVELOPER: TaskStatus.CREATED,
    Responsibility.QA: TaskStatus.DEV_DONE,
}


class ContextPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction_version: int = Field(gt=0)
    acceptance_criteria: list[ContextText] = Field(min_length=1)
    references: list[ContextText] = Field(default_factory=list)


class TaskContext(BaseModel):
    task_id: int
    title: str
    description: str
    branch: str
    status: TaskStatus
    responsibility: Responsibility
    instruction_version: int
    instructions: str
    model_requirement: ModelRequirement | None = None
    proof_request: str | None = None
    proof_required: bool | None = None
    acceptance_criteria: list[str]
    references: list[str]
    submissions: list[SubmissionHistoryEntry] | None = None
    allowed_actions: list[Literal[
        "get_context", "report_progress", "report_blocker", "complete_assignment", "review_assignment",
    ]] = Field(
        default_factory=lambda: ["get_context"],
    )


def publish_instructions(session: Session, responsibility: Responsibility, version: int, instructions: str) -> None:
    if version < 1 or not instructions.strip():
        raise ValueError("Provide a positive version and nonblank instructions.")
    session.add(RoleInstructions(responsibility=responsibility, version=version, instructions=instructions))
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise ValueError("That instruction version already exists for this responsibility.") from error


def set_task_context(
    session: Session, task_id: int, responsibility: Responsibility, policy: ContextPolicyInput,
) -> None:
    tasks = lock_task_rows(session, Task.id == task_id)
    if not tasks:
        raise ValueError("Task ID does not exist.")
    plan = session.get(TaskPlan, task_id, with_for_update=True)
    if plan is not None and tasks[0].status != TaskStatus.PENDING:
        raise ValueError("Task context can only be edited while a managed task is pending.")
    if session.get(RoleInstructions, (responsibility, policy.instruction_version)) is None:
        raise ValueError("Publish that instruction version for this responsibility first.")
    current = session.get(TaskContextPolicy, (task_id, responsibility), with_for_update=True)
    if current is None:
        current = TaskContextPolicy(task_id=task_id, responsibility=responsibility, required_skills=[])
        session.add(current)
    current.instruction_version = policy.instruction_version
    current.acceptance_criteria = policy.acceptance_criteria
    current.references = policy.references
    session.commit()


def ready_task_context(
    session: Session, task_id: int, responsibility: Responsibility,
) -> tuple[Task, TaskContextPolicy] | None:
    task = session.get(Task, task_id)
    if task is None or task.status != READY_STATUS[responsibility] or task.locked_by_id is not None:
        return None
    if session.get(AssignmentHold, task_id) is not None:
        return None
    plan = session.get(TaskPlan, task_id)
    if plan is not None and plan.blocker is not None and responsibility != Responsibility.PM:
        return None
    policy = session.get(TaskContextPolicy, (task_id, responsibility))
    return (task, policy) if policy is not None else None


def match_task_context(
    session: Session, task_id: int, responsibility: Responsibility, principal: Principal,
) -> TaskContext | None:
    """Return read-only context for an eligible stage of a known task."""
    if responsibility not in principal.responsibilities:
        return None
    stage = ready_task_context(session, task_id, responsibility)
    if stage is None:
        return None
    return build_task_context(session, *stage)


def build_task_context(session: Session, task: Task, policy: TaskContextPolicy) -> TaskContext | None:
    responsibility = policy.responsibility
    instructions = session.get(RoleInstructions, (responsibility, policy.instruction_version))
    if instructions is None:
        return None
    return TaskContext(
        task_id=task.id,
        title=task.title,
        description=task.description,
        branch=task.branch,
        status=task.status,
        responsibility=responsibility,
        instruction_version=instructions.version,
        instructions=instructions.instructions,
        model_requirement=read_model_requirements(session, task.id).get(responsibility.value)
        if model_capability_enabled() else None,
        proof_request=read_proof_request(session, task.id),
        acceptance_criteria=policy.acceptance_criteria,
        references=policy.references,
    )
