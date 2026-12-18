"""Reserve an eligible stage and grant its context to one provisioned worker."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import compare_digest, token_hex
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import and_, or_, update
from sqlmodel import Session, select

from src.models.assignment import (
    AssignmentDispatch, AssignmentHold, AssignmentLease, AssignmentProgress, AssignmentQueue,
    AssignmentReconciliation,
)
from src.models.assignment_context import RoleInstructions, TaskContextPolicy
from src.models.enums import TaskStatus
from src.models.execution import ExecutionAttempt
from src.models.identity import Credential, Identity, Responsibility, ResponsibilityGrant
from src.models.models import Changelog, Task
from src.models.orchestrator import OrchestratorSession
from src.models.submission import SubmissionReview, TaskSubmission
from src.models.task_planning import TaskPlan, TaskPrerequisite
from src.services.assignment_context import READY_STATUS, TaskContext, build_task_context
from src.services.execution import DispatchReport, ReportView, WorkerReport, ensure_assignment_execution, record_report
from src.services.identity_service import Principal, lock_identity
from src.services.orchestrator_inventory import (
    INVENTORY_TTL, Label, MappingValue, SessionID, _require_orchestrator, compatible_models,
)
from src.services.submission import (
    ReviewInput, ReviewView, SubmissionInput, SubmissionView, latest_submission, review_view, submission_view,
    task_submissions, validate_proof_review,
)
from src.services.task_planning import (
    VERIFIED, ModelRequirement, ModelStage, lock_task_rows, model_capability_enabled, read_model_requirements,
    proofs_enabled, read_proof_request, require_pm,
)


RESERVATION_TTL = timedelta(minutes=5)
CLAIM_TTL = timedelta(minutes=5)
AssignmentID = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
AssignmentToken = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
IdleReason = Literal[
    "inventory_unavailable", "no_available_slots", "no_models",
    "worker_unavailable", "no_eligible_stage", "requirements_unmet", "recovery_required",
]
WorkerAction = Literal["progress", "blocker"]
RecoveryState = Literal["reserved", "claimed", "lost_launch", "lost_child"]


class ReserveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: SessionID
    worker_identity_id: Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]
    model_id: Label | None = None
    reasoning_effort: MappingValue | None = None


class ReservedAssignment(BaseModel):
    status: Literal["reserved"] = "reserved"
    assignment_id: AssignmentID
    responsibility: ModelStage
    provider: str
    model_id: str
    reasoning_effort: str | None = None
    model_requirement: ModelRequirement | None = None
    expires_at: datetime


class IdleAssignment(BaseModel):
    status: Literal["idle"] = "idle"
    reason: IdleReason


DispatchResult = ReservedAssignment | IdleAssignment


class ProgressInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: SessionID
    notes: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    artifact: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] | None = None


class ProgressReceipt(BaseModel):
    assignment_id: AssignmentID
    request_id: SessionID
    outcome: Literal["checkpoint_saved", "blocked"]
    recorded_at: datetime
    expires_at: datetime | None = None


class CheckpointProvenance(BaseModel):
    assignment_id: AssignmentID
    run_id: SessionID
    recorded_at: datetime


class SavedCheckpoint(CheckpointProvenance):
    notes: str
    artifact: str | None = None
    artifact_source: CheckpointProvenance | None = None
    artifact_missing: bool = False


class RecoveryEntry(BaseModel):
    assignment_id: AssignmentID
    run_id: SessionID
    responsibility: ModelStage
    state: RecoveryState
    expires_at: datetime
    has_checkpoint: bool
    has_artifact: bool
    needs_reconciliation: bool


class RecoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: RecoveryState
    artifact_access: Literal["available", "missing"] | None = None


class RecoveryReceipt(BaseModel):
    assignment_id: AssignmentID
    outcome: Literal["observed", "released", "referred_to_pm"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _lock_queue(session: Session) -> None:
    # Acquire SQLite's write lock before reading. On MySQL every assignment
    # mutation first takes the same singleton row lock.
    session.execute(update(AssignmentQueue).where(AssignmentQueue.id == 1).values(id=AssignmentQueue.id))


def _active_assignments(session: Session):
    return session.exec(
        select(AssignmentDispatch, AssignmentLease)
        .join(AssignmentHold, AssignmentHold.dispatch_id == AssignmentDispatch.id)
        .outerjoin(AssignmentLease, AssignmentLease.dispatch_id == AssignmentDispatch.id)
        .order_by(AssignmentDispatch.id)
    ).all()


def _expiry(dispatch: AssignmentDispatch, lease: AssignmentLease | None) -> datetime:
    return lease.expires_at if lease is not None else dispatch.expires_at


def _needs_reconciliation(session: Session, dispatch: AssignmentDispatch, expires_at: datetime,
                          now: datetime, orchestrator_id: int, session_key: str) -> bool:
    if expires_at <= now:
        return True
    return (
        dispatch.orchestrator_id == orchestrator_id and dispatch.session_key != session_key
        and session.get(AssignmentReconciliation, (dispatch.id, orchestrator_id, session_key)) is None
    )


def _requirement(dispatch: AssignmentDispatch) -> ModelRequirement | None:
    if dispatch.minimum_capability is None:
        return None
    return ModelRequirement(
        minimum_capability=dispatch.minimum_capability, reasoning_effort=dispatch.reasoning_effort,
    )


def _result(dispatch: AssignmentDispatch) -> DispatchResult:
    if dispatch.idle_reason is not None:
        return IdleAssignment(reason=dispatch.idle_reason)
    return ReservedAssignment(
        assignment_id=dispatch.id,
        responsibility=dispatch.responsibility,
        provider=dispatch.provider,
        model_id=dispatch.model_id,
        reasoning_effort=dispatch.reasoning_effort,
        model_requirement=_requirement(dispatch),
        expires_at=dispatch.expires_at.replace(tzinfo=timezone.utc),
    )


def _independent_reviewer(session: Session, task_id: int, worker: Identity) -> bool:
    workers = set(session.exec(select(AssignmentDispatch.worker_identity_id).where(
        AssignmentDispatch.task_id == task_id,
        AssignmentDispatch.responsibility == Responsibility.DEVELOPER,
        AssignmentDispatch.claimed_at.is_not(None),
    )))
    legacy = set(session.exec(select(Changelog.changed_by).where(
        Changelog.task_id == task_id,
        Changelog.new_status == TaskStatus.DEV_DONE,
        Changelog.old_status != TaskStatus.DEV_DONE,
    )))
    # A legacy handoff carries the submitting agent ID, not an assignment.
    # Without any recorded contributor we cannot establish independence.
    return bool(workers or legacy) and worker.id not in workers and not (
        {f"v2:{worker.id}", worker.legacy_agent_id} & legacy
    )


def _candidate_stages(session: Session, roles: set[Responsibility]):
    stage_criteria = [
        and_(Task.status == READY_STATUS[role], TaskContextPolicy.responsibility == role)
        for role in roles
    ]
    return session.exec(
        select(Task.id, TaskContextPolicy.responsibility)
        .join(TaskPlan, TaskPlan.task_id == Task.id)
        .join(TaskContextPolicy, TaskContextPolicy.task_id == Task.id)
        .outerjoin(AssignmentHold, AssignmentHold.task_id == Task.id)
        .where(or_(*stage_criteria), Task.locked_by_id.is_(None), TaskPlan.blocker.is_(None),
               AssignmentHold.task_id.is_(None))
        .order_by(TaskPlan.priority.desc(), Task.id)
    ).all()


def stage_readiness_issue(
    session: Session, task_id: int, role: Responsibility, *, for_update: bool = False,
) -> Literal["missing_stage_context", "unverified_prerequisite"] | None:
    policy = session.get(TaskContextPolicy, (task_id, role), with_for_update=for_update)
    if policy is None or not policy.acceptance_criteria or session.get(
        RoleInstructions, (role, policy.instruction_version),
    ) is None:
        return "missing_stage_context"
    dependencies = session.exec(
        select(Task.status).select_from(TaskPrerequisite)
        .outerjoin(Task, Task.id == TaskPrerequisite.prerequisite_id)
        .where(TaskPrerequisite.task_id == task_id)
    )
    if any(status not in VERIFIED for status in dependencies):
        return "unverified_prerequisite"
    return None


def has_active_credential(identity_id):
    return select(Credential.id).where(
        Credential.identity_id == identity_id, Credential.revoked_at.is_(None),
    ).exists()


def credentialed_workers():
    return select(Identity, ResponsibilityGrant.responsibility).join(
        ResponsibilityGrant, ResponsibilityGrant.identity_id == Identity.id,
    ).where(
        ResponsibilityGrant.responsibility.in_((Responsibility.DEVELOPER, Responsibility.QA)),
        has_active_credential(Identity.id),
    )


def session_occupancy(session: Session, assignments, inventory: OrchestratorSession) -> int:
    return sum(
        item.orchestrator_id == inventory.identity_id and (
            item.session_key == inventory.session_key
            or session.get(AssignmentReconciliation, (item.id, inventory.identity_id, inventory.session_key)) is not None
        )
        for item, _ in assignments
    )


def _reserve_stage(
    session: Session, dispatch: AssignmentDispatch, inventory: OrchestratorSession,
    request: ReserveInput, worker: Identity, roles: set[Responsibility],
) -> IdleReason | None:
    incompatible = False
    enforce_model = model_capability_enabled()
    for task_id, role in _candidate_stages(session, roles):
        tasks = lock_task_rows(session, Task.id == task_id)
        if not tasks or tasks[0].status != READY_STATUS[role] or tasks[0].locked_by_id is not None:
            continue
        plan = session.get(TaskPlan, task_id, with_for_update=True)
        if plan is None or plan.blocker is not None or session.get(AssignmentHold, task_id) is not None:
            continue
        if stage_readiness_issue(session, task_id, role, for_update=True):
            continue
        if role == Responsibility.QA and not _independent_reviewer(session, task_id, worker):
            continue

        requirement = read_model_requirements(session, task_id, for_update=True).get(role.value) if enforce_model else None
        effort = requirement.reasoning_effort if requirement else request.reasoning_effort
        model = next((model for model in compatible_models(inventory, requirement)
                      if (request.model_id is None or model.model_id == request.model_id)
                      and (request.reasoning_effort is None or effort == request.reasoning_effort)
                      and (effort is None or effort in model.reasoning_efforts)), None)
        if model is None:
            incompatible = True
            continue

        dispatch.task_id = task_id
        dispatch.responsibility = role
        dispatch.worker_identity_id = worker.id
        dispatch.provider = inventory.provider
        dispatch.model_id = model.model_id
        dispatch.minimum_capability = requirement.minimum_capability if requirement else None
        dispatch.reasoning_effort = effort
        dispatch.expires_at = _utcnow() + RESERVATION_TTL
        session.add(dispatch)
        session.flush()
        session.add(AssignmentHold(task_id=task_id, worker_identity_id=worker.id, dispatch_id=dispatch.id))
        return None
    return "requirements_unmet" if incompatible else "no_eligible_stage"


def _dispatch(
    session: Session, principal: Principal, request: ReserveInput, dispatch: AssignmentDispatch,
) -> IdleReason | None:
    inventory = session.get(OrchestratorSession, (principal.identity_id, dispatch.session_key))
    now = _utcnow()
    if inventory is None or inventory.refreshed_at <= now - INVENTORY_TTL:
        return "inventory_unavailable"
    active = _active_assignments(session)
    if any(_needs_reconciliation(session, item, _expiry(item, lease), now,
                                 principal.identity_id, dispatch.session_key) for item, lease in active):
        return "recovery_required"
    if session_occupancy(session, active, inventory) >= inventory.available_concurrency:
        return "no_available_slots"
    if not inventory.models:
        return "no_models"
    worker = session.get(Identity, request.worker_identity_id)
    if worker is None or session.exec(select(AssignmentHold.task_id).where(
        AssignmentHold.worker_identity_id == worker.id,
    )).first() is not None:
        return "worker_unavailable"
    roles = {role for _, role in session.exec(credentialed_workers().where(Identity.id == worker.id))}
    if not roles:
        return "worker_unavailable"
    return _reserve_stage(session, dispatch, inventory, request, worker, roles)


def reserve_assignment(
    session: Session, principal: Principal, session_id: str, request: ReserveInput,
) -> DispatchResult:
    _require_orchestrator(principal)
    _lock_queue(session)
    lock_identity(session, Identity.id == principal.identity_id)
    run_key = sha256(request.run_id.encode()).hexdigest()
    existing = session.exec(select(AssignmentDispatch).where(
        AssignmentDispatch.orchestrator_id == principal.identity_id, AssignmentDispatch.run_key == run_key,
    )).one_or_none()
    if existing is not None:
        return _result(existing)

    dispatch = AssignmentDispatch(
        id=token_hex(16),
        orchestrator_id=principal.identity_id,
        session_key=sha256(session_id.encode()).hexdigest(),
        run_key=run_key,
        run_id=request.run_id,
    )
    reserved_at = _utcnow()
    dispatch.idle_reason = _dispatch(session, principal, request, dispatch)
    session.add(dispatch)
    session.flush()
    ensure_assignment_execution(session, dispatch, "dispatch", reserved_at=reserved_at, origin_session_id=session_id)
    if dispatch.idle_reason is None:
        ensure_assignment_execution(session, dispatch, "worker", origin_session_id=session_id)
    result = _result(dispatch)
    session.commit()
    return result


def _worker_dispatch(session: Session, principal: Principal, assignment_id: str) -> AssignmentDispatch:
    dispatch = session.get(AssignmentDispatch, assignment_id)
    if (dispatch is None or dispatch.worker_identity_id != principal.identity_id
            or dispatch.responsibility not in principal.responsibilities):
        raise HTTPException(404, "Assignment not found")
    return dispatch


def _require_active(
    session: Session, dispatch: AssignmentDispatch, expires_at: datetime, now: datetime,
) -> AssignmentHold:
    hold = session.get(AssignmentHold, dispatch.task_id)
    if hold is None or hold.dispatch_id != dispatch.id or expires_at <= now:
        raise HTTPException(409, "Assignment is no longer active")
    return hold


def assignment_context(
    session: Session, principal: Principal, assignment_id: str, *, claim: bool,
) -> tuple[TaskContext, datetime, SavedCheckpoint | None, str | None]:
    if claim:
        _lock_queue(session)
    dispatch = _worker_dispatch(session, principal, assignment_id)
    lease = session.get(AssignmentLease, dispatch.id)
    now = _utcnow()
    expires_at = _expiry(dispatch, lease)
    _require_active(session, dispatch, expires_at, now)
    if claim and dispatch.claimed_at is not None:
        raise HTTPException(409, "Assignment has already been claimed")
    if not claim and dispatch.claimed_at is None:
        raise HTTPException(409, "Claim the assignment before reading context")

    task = session.get(Task, dispatch.task_id)
    policy = session.get(TaskContextPolicy, (dispatch.task_id, dispatch.responsibility))
    context = build_task_context(session, task, policy) if task and policy else None
    if context is None or task.status != READY_STATUS[dispatch.responsibility] or task.locked_by_id is not None:
        raise HTTPException(409, "Assignment context is unavailable")
    context.model_requirement = _requirement(dispatch)
    token = None
    if claim:
        token = token_hex(32)
        expires_at = now + CLAIM_TTL
        dispatch.claimed_at = now
        execution = ensure_assignment_execution(session, dispatch, "worker")
        execution.started_at = now
        execution.state = "claimed"
        session.add(AssignmentLease(dispatch_id=dispatch.id, token_digest=sha256(token.encode()).hexdigest(),
                                    expires_at=expires_at))
    if claim or lease is not None:
        context.allowed_actions.extend(["report_progress", "report_blocker"])
        context.submissions = task_submissions(session, task.id, before_assignment_id=dispatch.id)
        if dispatch.responsibility == Responsibility.DEVELOPER:
            context.proof_required = proofs_enabled()
            context.allowed_actions.append("complete_assignment")
        elif context.submissions and context.submissions[-1].review is None:
            context.allowed_actions.append("review_assignment")
    return context, expires_at.replace(tzinfo=timezone.utc), _saved_checkpoint(session, dispatch), token


CheckpointRecord = tuple[AssignmentProgress, AssignmentDispatch]


@dataclass(frozen=True)
class _StageCheckpoint:
    latest: CheckpointRecord
    artifact: CheckpointRecord | None


def _latest_checkpoint(session: Session, task_id: int, responsibility: Responsibility) -> _StageCheckpoint | None:
    records = (
        select(AssignmentProgress, AssignmentDispatch)
        .join(AssignmentDispatch, AssignmentDispatch.id == AssignmentProgress.dispatch_id)
        .where(AssignmentDispatch.task_id == task_id, AssignmentDispatch.responsibility == responsibility)
        .order_by(AssignmentProgress.id.desc())
        .limit(1)
    )
    latest = session.exec(records.where(
        or_(AssignmentProgress.action == "progress", AssignmentProgress.artifact.is_not(None)),
    )).first()
    if latest is None:
        return None
    if latest[0].artifact is not None:
        return _StageCheckpoint(latest, latest)
    # Read the artifact as of this notes checkpoint, including ones from earlier attempts.
    artifact = session.exec(records.where(
        AssignmentProgress.artifact.is_not(None), AssignmentProgress.id < latest[0].id,
    )).first()
    return _StageCheckpoint(latest, artifact)


def _checkpoint_view(session: Session, checkpoint: _StageCheckpoint) -> SavedCheckpoint:
    artifact = None
    artifact_source = None
    missing = False
    if checkpoint.artifact is not None:
        saved, saver = checkpoint.artifact
        artifact = saved.artifact
        artifact_source = CheckpointProvenance(
            assignment_id=saver.id, run_id=saver.run_id, recorded_at=saved.recorded_at.replace(tzinfo=timezone.utc),
        )
        outcome = session.exec(
            select(AssignmentReconciliation.outcome)
            .where(AssignmentReconciliation.checkpoint_id == saved.id)
            .order_by(AssignmentReconciliation.recorded_at.desc(), AssignmentReconciliation.dispatch_id.desc())
            .limit(1)
        ).first()
        missing = outcome == "referred_to_pm"
    progress, dispatch = checkpoint.latest
    return SavedCheckpoint(
        assignment_id=dispatch.id, run_id=dispatch.run_id, recorded_at=progress.recorded_at.replace(tzinfo=timezone.utc),
        notes=progress.notes, artifact=artifact, artifact_source=artifact_source, artifact_missing=missing,
    )


def _saved_checkpoint(session: Session, dispatch: AssignmentDispatch) -> SavedCheckpoint | None:
    checkpoint = _latest_checkpoint(session, dispatch.task_id, dispatch.responsibility)
    return _checkpoint_view(session, checkpoint) if checkpoint else None


def read_recovery_checkpoint(session: Session, principal: Principal, task_id: int,
                             responsibility: ModelStage) -> SavedCheckpoint:
    require_pm(principal)
    checkpoint = _latest_checkpoint(session, task_id, Responsibility(responsibility))
    if checkpoint is None:
        raise HTTPException(404, "Checkpoint not found")
    return _checkpoint_view(session, checkpoint)


def _block_and_release(session: Session, dispatch: AssignmentDispatch, actor: Principal,
                       now: datetime, notes: str) -> None:
    tasks = lock_task_rows(session, Task.id == dispatch.task_id)
    plan = session.get(TaskPlan, dispatch.task_id, with_for_update=True)
    if not tasks or plan is None or plan.blocker is not None:
        raise HTTPException(409, "Assignment stage is unavailable")
    task = tasks[0]
    plan.blocker = notes
    plan.revision += 1
    task.updated_at = now
    session.add(Changelog(task_id=task.id, old_status=task.status, new_status=task.status,
                          changed_by=f"v2:{actor.identity_id}", notes=notes))
    session.delete(session.get(AssignmentHold, dispatch.task_id))


def _progress_receipt(event: AssignmentProgress, request_id: str) -> ProgressReceipt:
    return ProgressReceipt(
        assignment_id=event.dispatch_id, request_id=request_id,
        outcome="checkpoint_saved" if event.action == "progress" else "blocked",
        recorded_at=event.recorded_at.replace(tzinfo=timezone.utc),
        expires_at=event.renewed_until.replace(tzinfo=timezone.utc) if event.renewed_until else None,
    )


def record_assignment_progress(
    session: Session, principal: Principal, assignment_id: str, token: str,
    action: WorkerAction, request: ProgressInput,
) -> ProgressReceipt:
    _lock_queue(session)
    dispatch = _worker_dispatch(session, principal, assignment_id)
    lease = session.get(AssignmentLease, dispatch.id)
    if lease is None or not compare_digest(lease.token_digest, sha256(token.encode()).hexdigest()):
        raise HTTPException(409, "Current assignment token required")

    request_key = sha256(request.request_id.encode()).hexdigest()
    existing = session.exec(select(AssignmentProgress).where(
        AssignmentProgress.dispatch_id == dispatch.id, AssignmentProgress.request_key == request_key,
    )).one_or_none()
    if existing is not None and (existing.action, existing.notes, existing.artifact) != (
        action, request.notes, request.artifact,
    ):
        raise HTTPException(409, "Request ID already used with different content")
    # A blocker ends its own lease. A retry of that exact write only retrieves
    # its stored receipt and can never modify this stage or a later assignment.
    if existing is not None and action == "blocker":
        return _progress_receipt(existing, request.request_id)

    now = _utcnow()
    _require_active(session, dispatch, lease.expires_at, now)
    if existing is not None:
        return _progress_receipt(existing, request.request_id)
    renewed_until = None
    if action == "progress":
        renewed_until = max(lease.expires_at, now + CLAIM_TTL)
        lease.expires_at = renewed_until
    else:
        _block_and_release(session, dispatch, principal, now, request.notes)
        execution = ensure_assignment_execution(session, dispatch, "worker")
        execution.state = "blocked"
        execution.finished_at = execution.finished_at or now
    event = AssignmentProgress(dispatch_id=dispatch.id, request_key=request_key, action=action,
                               notes=request.notes, artifact=request.artifact, recorded_at=now,
                               renewed_until=renewed_until)
    session.add(event)
    result = _progress_receipt(event, request.request_id)
    session.commit()
    return result


def _recovery_state(dispatch: AssignmentDispatch, expires_at: datetime, now: datetime) -> RecoveryState:
    if expires_at <= now:
        return "lost_launch" if dispatch.claimed_at is None else "lost_child"
    return "reserved" if dispatch.claimed_at is None else "claimed"


def list_recovery(session: Session, principal: Principal, session_id: str) -> list[RecoveryEntry]:
    _require_orchestrator(principal)
    session_key = sha256(session_id.encode()).hexdigest()
    now = _utcnow()
    results = []
    for dispatch, lease in _active_assignments(session):
        expires_at = _expiry(dispatch, lease)
        if dispatch.orchestrator_id != principal.identity_id and expires_at > now:
            continue
        checkpoint = _latest_checkpoint(session, dispatch.task_id, dispatch.responsibility)
        results.append(RecoveryEntry(
            assignment_id=dispatch.id, run_id=dispatch.run_id, responsibility=dispatch.responsibility,
            state=_recovery_state(dispatch, expires_at, now), expires_at=expires_at.replace(tzinfo=timezone.utc),
            has_checkpoint=checkpoint is not None, has_artifact=checkpoint is not None and checkpoint.artifact is not None,
            needs_reconciliation=_needs_reconciliation(session, dispatch, expires_at, now,
                                                       principal.identity_id, session_key),
        ))
    return results


def reconcile_assignment(
    session: Session, principal: Principal, session_id: str, assignment_id: str, request: RecoveryInput,
) -> RecoveryReceipt:
    _require_orchestrator(principal)
    _lock_queue(session)
    key = sha256(session_id.encode()).hexdigest()
    now = _utcnow()
    inventory = session.get(OrchestratorSession, (principal.identity_id, key))
    if inventory is None or inventory.refreshed_at <= now - INVENTORY_TTL:
        raise HTTPException(409, "Register an active orchestrator session before reconciling")
    dispatch = session.get(AssignmentDispatch, assignment_id)
    if dispatch is None or dispatch.task_id is None:
        raise HTTPException(404, "Assignment not found")
    previous = session.get(AssignmentReconciliation, (dispatch.id, principal.identity_id, key))
    hold = session.get(AssignmentHold, dispatch.task_id)
    if hold is None or hold.dispatch_id != dispatch.id:
        if previous is not None and previous.outcome != "observed" and previous.state == request.state:
            return RecoveryReceipt(assignment_id=dispatch.id, outcome=previous.outcome)
        raise HTTPException(409, "Assignment is no longer active")

    state = _recovery_state(dispatch, _expiry(dispatch, session.get(AssignmentLease, dispatch.id)), now)
    live = state in ("reserved", "claimed")
    if live and dispatch.orchestrator_id != principal.identity_id:
        raise HTTPException(404, "Assignment not found")
    if request.state != state:
        raise HTTPException(409, "Assignment state changed. Read recovery status again.")

    outcome = "observed"
    checkpoint_id = None
    if live:
        if request.artifact_access is not None:
            raise HTTPException(422, "Artifact access applies to an expired assignment")
    else:
        checkpoint = _latest_checkpoint(session, dispatch.task_id, dispatch.responsibility)
        artifact = checkpoint.artifact if checkpoint is not None else None
        if (artifact is not None) != (request.artifact_access is not None):
            raise HTTPException(422, "Provide the artifact access outcome when a saved checkpoint has an artifact")
        if artifact is not None:
            checkpoint_id = artifact[0].id
        if request.artifact_access == "missing":
            _block_and_release(session, dispatch, principal, now,
                               f"Checkpoint artifact is inaccessible. PM review required for assignment {dispatch.id}.")
            outcome = "referred_to_pm"
        else:
            session.delete(hold)
            outcome = "released"
        execution = ensure_assignment_execution(session, dispatch, "worker")
        execution.state = state
        execution.finished_at = execution.finished_at or now

    if previous is None:
        previous = AssignmentReconciliation(dispatch_id=dispatch.id, orchestrator_id=principal.identity_id,
                                            session_key=key)
        session.add(previous)
    previous.state = state
    previous.outcome = outcome
    previous.recorded_at = now
    previous.checkpoint_id = checkpoint_id
    session.commit()
    return RecoveryReceipt(assignment_id=dispatch.id, outcome=outcome)


def report_dispatch_execution(session: Session, principal: Principal, session_id: str, run_id: str,
                              request: DispatchReport) -> ReportView:
    _require_orchestrator(principal)
    _lock_queue(session)
    dispatch = session.exec(select(AssignmentDispatch).where(
        AssignmentDispatch.orchestrator_id == principal.identity_id,
        AssignmentDispatch.run_key == sha256(run_id.encode()).hexdigest(),
        AssignmentDispatch.session_key == sha256(session_id.encode()).hexdigest(),
    )).one_or_none()
    if dispatch is None:
        raise HTTPException(404, "Dispatch run not found")
    execution = ensure_assignment_execution(session, dispatch, "dispatch", origin_session_id=session_id)
    return record_report(session, execution, request, _utcnow())


def report_worker_execution(session: Session, principal: Principal, assignment_id: str, token: str,
                            request: WorkerReport) -> ReportView:
    _lock_queue(session)
    dispatch = _worker_dispatch(session, principal, assignment_id)
    lease = session.get(AssignmentLease, dispatch.id)
    if lease is None or not compare_digest(lease.token_digest, sha256(token.encode()).hexdigest()):
        raise HTTPException(409, "Current assignment token required")
    now = _utcnow()
    _require_active(session, dispatch, lease.expires_at, now)
    execution = ensure_assignment_execution(session, dispatch, "worker")
    return record_report(session, execution, request, now)


def _handoff_owner(
    session: Session, principal: Principal, assignment_id: str, token: str, role: Responsibility,
) -> tuple[AssignmentDispatch, AssignmentLease]:
    _lock_queue(session)
    dispatch = _worker_dispatch(session, principal, assignment_id)
    if dispatch.responsibility != role:
        raise HTTPException(403, f"{role.value} assignment required")
    lease = session.get(AssignmentLease, dispatch.id)
    if lease is None or not compare_digest(lease.token_digest, sha256(token.encode()).hexdigest()):
        raise HTTPException(409, "Current assignment token required")
    return dispatch, lease


def _handoff_stage(
    session: Session, dispatch: AssignmentDispatch, lease: AssignmentLease, now: datetime,
) -> tuple[Task, TaskPlan, AssignmentHold]:
    hold = _require_active(session, dispatch, lease.expires_at, now)
    tasks = lock_task_rows(session, Task.id == dispatch.task_id)
    plan = session.get(TaskPlan, dispatch.task_id, with_for_update=True)
    if (not tasks or plan is None or plan.blocker is not None or tasks[0].locked_by_id is not None
            or tasks[0].status != READY_STATUS[dispatch.responsibility]):
        raise HTTPException(409, "Assignment stage is unavailable")
    return tasks[0], plan, hold


def _finish_handoff(
    session: Session, task: Task, plan: TaskPlan, hold: AssignmentHold, execution: ExecutionAttempt,
    status: TaskStatus, state: str, contribution: str, now: datetime,
) -> None:
    session.add(Changelog(
        task_id=task.id, old_status=task.status, new_status=status, changed_by=f"v2:{execution.actor_id}",
        notes=contribution, changed_at=now,
    ))
    task.status = status
    plan.revision += 1
    task.updated_at = now
    execution.state = state
    execution.finished_at = now
    execution.contribution = contribution
    session.delete(hold)
    session.commit()


def complete_assignment(
    session: Session, principal: Principal, assignment_id: str, token: str, request: SubmissionInput,
) -> SubmissionView:
    dispatch, lease = _handoff_owner(session, principal, assignment_id, token, Responsibility.DEVELOPER)
    execution = ensure_assignment_execution(session, dispatch, "worker")
    body = request.model_dump(mode="json")
    existing = session.get(TaskSubmission, execution.id)
    if existing is not None:
        if existing.body != body:
            raise HTTPException(409, "Assignment already has a different submission")
        return submission_view(existing, execution)

    now = _utcnow()
    task, plan, hold = _handoff_stage(session, dispatch, lease, now)
    required = proofs_enabled()
    if required and request.proof_ref is None:
        raise HTTPException(422, "A proof file or link is required")
    submission = TaskSubmission(
        execution_id=execution.id, recorded_at=now, body=body, proof_required=required,
        proof_request=read_proof_request(session, task.id, for_update=True),
    )
    session.add(submission)
    result = submission_view(submission, execution)
    _finish_handoff(session, task, plan, hold, execution, TaskStatus.DEV_DONE, "submitted", request.contribution, now)
    return result


def review_assignment(
    session: Session, principal: Principal, assignment_id: str, token: str, request: ReviewInput,
) -> ReviewView:
    dispatch, lease = _handoff_owner(session, principal, assignment_id, token, Responsibility.QA)
    execution = ensure_assignment_execution(session, dispatch, "worker")
    body = request.model_dump(mode="json", exclude={"submission_id"})
    existing = session.get(SubmissionReview, execution.id)
    if existing is not None:
        if existing.submission_id != request.submission_id or existing.body != body:
            raise HTTPException(409, "Assignment already has a different review")
        return review_view(existing, execution)

    now = _utcnow()
    task, plan, hold = _handoff_stage(session, dispatch, lease, now)
    if not _independent_reviewer(session, task.id, session.get(Identity, principal.identity_id)):
        raise HTTPException(403, "An independent reviewer is required")
    submission = latest_submission(session, task.id)
    if (submission is None or submission.execution_id != request.submission_id
            or submission.execution_id >= execution.id):
        raise HTTPException(409, "The current submission ID is required")
    if session.exec(select(SubmissionReview.execution_id).where(
        SubmissionReview.submission_id == submission.execution_id,
    )).first() is not None:
        raise HTTPException(409, "Submission already has a verdict")
    validate_proof_review(submission, request)
    review = SubmissionReview(execution_id=execution.id, submission_id=submission.execution_id, body=body,
                              recorded_at=now)
    session.add(review)
    result = review_view(review, execution)
    status = TaskStatus.QA_DONE if request.verdict == "approved" else TaskStatus.CREATED
    _finish_handoff(session, task, plan, hold, execution, status, request.verdict, request.findings, now)
    return result
