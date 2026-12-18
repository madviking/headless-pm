"""Read current workflow readiness and recorded service observations for the dashboard."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from src.models.document_enums import ServiceStatus
from src.models.enums import TaskStatus
from src.models.execution import ExecutionAttempt
from src.models.identity import Responsibility
from src.models.models import Service, Task
from src.models.orchestrator import OrchestratorSession
from src.models.task_planning import TaskPlan
from src.services.assignment import (
    _active_assignments, _expiry, _independent_reviewer, _needs_reconciliation, _recovery_state,
    credentialed_workers, has_active_credential, session_occupancy, stage_readiness_issue,
)
from src.services.assignment_context import READY_STATUS
from src.services.orchestrator_inventory import INVENTORY_TTL, compatible_models
from src.services.task_planning import ModelRequirement, model_capability_enabled, read_model_requirements


STAGE_ROLES = {READY_STATUS[role]: role for role in (Responsibility.DEVELOPER, Responsibility.QA)}


class HealthSession(BaseModel):
    orchestrator_id: int
    session_id: str
    refreshed_at: datetime
    expires_at: datetime


class HealthIssue(BaseModel):
    code: str
    task_ids: list[int]
    sessions: list[HealthSession]
    assignment_id: str | None = None
    observed_at: datetime
    evidence_at: datetime | None = None
    reason: str
    responsible_role: Literal["pm", "orchestrator"]
    next_step: str
    model_requirement: ModelRequirement | None = None


class HealthAssignment(BaseModel):
    task_id: int
    assignment_id: str
    session_id: str | None
    orchestrator_id: int
    execution_id: int | None
    responsibility: Responsibility
    state: Literal["reserved", "claimed", "lost_launch", "lost_child", "unknown"]
    expires_at: datetime | None


class WorkflowHealth(BaseModel):
    state: Literal["idle", "ready", "active", "blocked", "waiting"]
    released: int
    ready: int
    active: int
    blocked: int
    planned_blocked: int = 0
    waiting: int
    sessions: list[HealthSession]
    assignments: list[HealthAssignment]
    issues: list[HealthIssue]


class ServiceObservation(BaseModel):
    name: str
    status: ServiceStatus
    observed_at: datetime
    source: Literal["heartbeat", "ping", "registry"]


class HealthSource(BaseModel):
    status: Literal["available", "unavailable"]
    observed_at: datetime
    reason: str | None = None
    responsible_role: Literal["operator"] | None = None
    next_step: str | None = None


class DashboardHealth(BaseModel):
    observed_at: datetime
    api: HealthSource
    service_registry: HealthSource
    workflow_data: HealthSource
    services: list[ServiceObservation] | None = None
    workflow: WorkflowHealth | None = None


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc)


def _session_reference(row: OrchestratorSession) -> HealthSession:
    return HealthSession(
        orchestrator_id=row.identity_id, session_id=row.session_id, refreshed_at=_utc(row.refreshed_at),
        expires_at=_utc(row.refreshed_at + INVENTORY_TTL),
    )


def _read_workflow(session: Session, now: datetime) -> WorkflowHealth:
    connection = session.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")

    work = session.exec(
        select(Task, TaskPlan).join(TaskPlan, TaskPlan.task_id == Task.id).where(
            Task.status.in_(tuple(STAGE_ROLES)),
        ).order_by(TaskPlan.priority.desc(), Task.id)
    ).all()
    holds = _active_assignments(session)
    inventories = session.exec(select(OrchestratorSession).order_by(
        OrchestratorSession.refreshed_at.desc(), OrchestratorSession.identity_id, OrchestratorSession.session_key,
    )).all()
    credentialed_owners = set(session.exec(select(OrchestratorSession.identity_id).where(
        has_active_credential(OrchestratorSession.identity_id),
    ).distinct()))
    origins = {(row.identity_id, row.session_key): row for row in inventories}
    usable = [row for row in inventories if row.identity_id in credentialed_owners]
    fresh = [row for row in usable if row.refreshed_at > now - INVENTORY_TTL]
    hold_workers = {dispatch.worker_identity_id for dispatch, _ in holds}
    workers = defaultdict(list)
    for worker, role in session.exec(credentialed_workers()):
        workers[role].append(worker)

    observed_at = _utc(now)
    issues: dict[tuple, HealthIssue] = {}
    counts = dict(ready=0, active=0, blocked=0, waiting=0)

    def issue(code, task_id, reason, role, next_step, *, sessions=(),
              evidence_at=None, assignment_id=None, requirement=None, released=True):
        key = (code, tuple((row.identity_id, row.session_key) for row in sessions), evidence_at, assignment_id,
               requirement.minimum_capability if requirement else None,
               requirement.reasoning_effort if requirement else None)
        if key not in issues:
            issues[key] = HealthIssue(
                code=code, task_ids=[], sessions=[_session_reference(row) for row in sessions],
                assignment_id=assignment_id,
                observed_at=observed_at, evidence_at=_utc(evidence_at) if evidence_at else None,
                reason=reason, responsible_role=role, next_step=next_step, model_requirement=requirement,
            )
        issues[key].task_ids.append(task_id)
        if released:
            counts["blocked"] += 1

    assignments = []
    dispatch_recovery_required = False
    execution_ids = dict(session.exec(select(ExecutionAttempt.assignment_id, ExecutionAttempt.id).where(
        ExecutionAttempt.assignment_id.in_([dispatch.id for dispatch, _ in holds]), ExecutionAttempt.kind == "worker",
    )).all()) if holds else {}
    for dispatch, lease in holds:
        # Dispatch uses the reservation deadline as a fallback. Only a lease can date worker expiry.
        dispatch_deadline = _expiry(dispatch, lease)
        dispatch_recovery_required = dispatch_recovery_required or dispatch_deadline <= now
        missing_lease = dispatch.claimed_at is not None and lease is None
        state = "unknown" if missing_lease else _recovery_state(dispatch, dispatch_deadline, now)
        origin = origins.get((dispatch.orchestrator_id, dispatch.session_key))
        assignments.append(HealthAssignment(
            task_id=dispatch.task_id, assignment_id=dispatch.id, session_id=origin.session_id if origin else None,
            orchestrator_id=dispatch.orchestrator_id, execution_id=execution_ids.get(dispatch.id),
            responsibility=dispatch.responsibility, state=state,
            expires_at=None if missing_lease else _utc(dispatch_deadline),
        ))
        if missing_lease:
            issue("missing_worker_lease", dispatch.task_id,
                  "A claim was recorded, but its worker lease is missing.",
                  "orchestrator", "Check the worker session and assignment history before reconciling the hold.",
                  sessions=(origin,) if origin else (), evidence_at=dispatch.claimed_at, assignment_id=dispatch.id)
        elif state in ("lost_launch", "lost_child"):
            issue("expired_ownership", dispatch.task_id,
                  "A launch reservation expired before claim." if state == "lost_launch" else "A worker lease expired.",
                  "orchestrator", "Check any saved checkpoint and reconcile the expired assignment.",
                  sessions=(origin,) if origin else (), evidence_at=dispatch_deadline, assignment_id=dispatch.id)
        else:
            counts["active"] += 1

    session_capacity = {
        (row.identity_id, row.session_key): session_occupancy(session, holds, row) for row in fresh
    }
    session_recovery = {
        (row.identity_id, row.session_key) for row in fresh
        if not dispatch_recovery_required and any(_needs_reconciliation(
            session, dispatch, _expiry(dispatch, lease), now, row.identity_id, row.session_key,
        ) for dispatch, lease in holds)
    }
    capability_check = model_capability_enabled()
    held_tasks = {assignment.task_id for assignment in assignments}
    for task, plan in work:
        if task.id in held_tasks:
            continue
        role = STAGE_ROLES[task.status]
        if plan.blocker is not None:
            issue("plan_blocked", task.id, "The task plan has a recorded blocker.", "pm",
                  "Read the task blocker and unblock the plan after resolving it.")
            continue
        if task.locked_by_id is not None:
            issue("legacy_lock", task.id, "A legacy task lock prevents a scoped reservation.", "pm",
                  "Verify legacy ownership before resolving the lock.")
            continue
        stage_issue = stage_readiness_issue(session, task.id, role)
        if stage_issue == "missing_stage_context":
            issue(stage_issue, task.id, "The stage lacks acceptance criteria or its instruction version.",
                  "pm", "Restore the required stage context through the planning workflow.")
            continue
        if stage_issue == "unverified_prerequisite":
            issue(stage_issue, task.id, "At least one prerequisite is missing or has no verified status.",
                  "pm", "Review the task prerequisites and finish their verification.")
            continue
        eligible_workers = [worker for worker in workers[role]
                            if role != Responsibility.QA or _independent_reviewer(session, task.id, worker)]
        if not eligible_workers:
            if role == Responsibility.QA:
                issue("no_independent_reviewer", task.id,
                      "No credentialed QA identity passes the assignment independence check.", "pm",
                      "Confirm contributor history and provision an independent QA identity if needed.")
            else:
                issue("no_developer", task.id, "No developer identity has a usable credential.", "pm",
                      "Provision a developer identity with an active credential.")
            continue
        if not fresh:
            latest = usable[0] if usable else None
            issue("stale_inventory" if latest else "missing_inventory", task.id,
                  "The latest usable orchestrator inventory has expired." if latest else
                  "No currently credentialed orchestrator has advertised inventory.",
                  "orchestrator", "Advertise current models, reasoning efforts and available concurrency.",
                  sessions=(latest,) if latest else (), evidence_at=latest.refreshed_at if latest else None)
            continue
        if not any(row.models for row in fresh):
            issue("no_launchable_models", task.id, "Current inventories contain no launchable models.",
                  "orchestrator", "Advertise a model the host can launch.", sessions=fresh)
            continue
        requirement = read_model_requirements(session, task.id).get(role.value) if capability_check else None
        matching = [row for row in fresh if compatible_models(row, requirement)]
        if not matching:
            issue("incompatible_model", task.id, "No advertised model meets the stage capability and reasoning effort.",
                  "orchestrator", "Advertise a model supporting the required capability and effort.",
                  sessions=fresh, requirement=requirement)
            continue
        # The dispatch deadline gates the queue. The held task already has a diagnostic.
        if dispatch_recovery_required:
            counts["waiting"] += 1
            continue
        available_sessions = [row for row in matching if (row.identity_id, row.session_key) not in session_recovery]
        if not available_sessions:
            issue("session_reconciliation_required", task.id,
                  "Matching sessions must reconcile assignment holds from an earlier session.",
                  "orchestrator", "Review recovery status for the matching session and reconcile its earlier holds.",
                  sessions=matching)
            continue
        slots = [row for row in available_sessions
                 if row.available_concurrency > session_capacity[(row.identity_id, row.session_key)]]
        free_worker = any(worker.id not in hold_workers for worker in eligible_workers)
        if slots and free_worker:
            counts["ready"] += 1
        elif all(row.available_concurrency == 0 for row in available_sessions):
            issue("no_advertised_capacity", task.id, "Matching sessions advertise zero concurrency.", "orchestrator",
                  "Refresh inventory when the host can accept work.",
                  sessions=available_sessions)
        else:
            counts["waiting"] += 1

    planned_blockers = session.exec(select(Task.id).join(TaskPlan, TaskPlan.task_id == Task.id).where(
        Task.status == TaskStatus.PENDING, TaskPlan.blocker.is_not(None),
    ).order_by(Task.id)).all()
    for task_id in planned_blockers:
        issue("plan_blocked", task_id, "The task plan has a recorded blocker.", "pm",
              "Read the task blocker and unblock the plan after resolving it.", released=False)

    released = sum(counts.values())
    state = next((name for name in ("ready", "blocked", "active", "waiting") if counts[name]), "idle")
    return WorkflowHealth(
        state=state, released=released, **counts, planned_blocked=len(planned_blockers),
        sessions=[_session_reference(row) for row in fresh],
        assignments=assignments, issues=list(issues.values()),
    )


def _read_services(session: Session) -> list[ServiceObservation]:
    # Read only status and observation times already recorded by the existing checker and heartbeat route.
    observations = []
    for name, status, heartbeat, ping, updated in session.exec(select(
        Service.service_name, Service.status, Service.last_heartbeat, Service.last_ping_at, Service.updated_at,
    ).order_by(Service.service_name)):
        if ping is not None and (heartbeat is None or ping >= heartbeat):
            at, source = ping, "ping"
        elif heartbeat is not None:
            at, source = heartbeat, "heartbeat"
        else:
            at, source = updated, "registry"
        observations.append(ServiceObservation(name=name, status=status, observed_at=_utc(at), source=source))
    return observations


def read_dashboard_health(session: Session, now: datetime) -> DashboardHealth:
    observed_at = _utc(now)
    available = HealthSource(status="available", observed_at=observed_at)
    result = DashboardHealth(observed_at=observed_at, api=available, service_registry=available, workflow_data=available)
    try:
        result.workflow = _read_workflow(session, now)
    except (SQLAlchemyError, ValidationError):
        result.workflow_data = HealthSource(
            status="unavailable", observed_at=observed_at, reason="Workflow data could not be read.",
            responsible_role="operator", next_step="Restore access to the project workflow data, then refresh.",
        )
    finally:
        session.rollback()
    try:
        result.services = _read_services(session)
    except SQLAlchemyError:
        result.service_registry = HealthSource(
            status="unavailable", observed_at=observed_at, reason="The service registry could not be read.",
            responsible_role="operator", next_step="Restore access to the service registry, then refresh.",
        )
    return result
