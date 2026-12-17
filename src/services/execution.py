"""Attribute attempts from server state and accept scoped, replayable observations."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func
from sqlmodel import Session, select

from src.models.assignment import AssignmentDispatch
from src.models.enums import TaskStatus
from src.models.execution import ExecutionAttempt, ExecutionReport
from src.models.models import Changelog
from src.models.orchestrator import OrchestratorSession


RunID = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9._-]+$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Effort = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Contribution = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Quantity = Annotated[int, Field(ge=0, le=9_007_199_254_740_991, strict=True)]


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: Quantity | None = None
    output_tokens: Quantity | None = None


class Cost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    amount_microunits: Quantity


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observed_provider: Label | None = None
    observed_model: Label | None = None
    observed_effort: Effort | None = None
    usage: Usage | None = None
    cost: Cost | None = None


class PlanningExecution(Observation):
    run_id: RunID | None = None
    task_part: Label | None = None


class DispatchReport(Observation):
    request_id: RunID
    phase: Literal["started", "finished"]
    outcome: Literal["completed", "failed", "interrupted"] | None = None

    @model_validator(mode="after")
    def require_outcome_on_finish(self):
        if (self.phase == "finished") != (self.outcome is not None):
            raise ValueError("An outcome is required only on a finished report")
        return self


class WorkerReport(DispatchReport):
    task_part: Label | None = None
    contribution: Contribution | None = None
    submission_ref: Reference | None = None
    proof_ref: Reference | None = None


class ReportView(Observation):
    execution_id: int
    recorded_at: datetime
    request_id: str | None = None
    phase: Literal["started", "finished"]
    outcome: Literal["completed", "failed", "interrupted"] | None = None
    task_part: str | None = None
    contribution: str | None = None
    submission_ref: str | None = None
    proof_ref: str | None = None


class ExecutionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    assignment_id: str | None
    actor_id: int
    kind: str
    stage: str
    responsibility: str | None
    attempt: int
    run_id: str
    session_id: str | None
    requested_capability: str | None
    requested_effort: str | None
    selected_provider: str | None
    selected_model: str | None
    selected_effort: str | None
    started_at: datetime | None
    finished_at: datetime | None
    state: str
    contribution: str | None
    reports: list[ReportView] = Field(default_factory=list)


def aware(time: datetime | None) -> datetime | None:
    return time.replace(tzinfo=timezone.utc) if time is not None else None


def _next_attempt(session: Session, task_id: int | None, kind: str, *, stage: str | None = None) -> int:
    if task_id is None:
        return 1
    statement = select(func.max(ExecutionAttempt.attempt)).where(
        ExecutionAttempt.task_id == task_id, ExecutionAttempt.kind == kind,
    )
    if stage == "qa":
        statement = statement.where(ExecutionAttempt.stage == "qa")
    elif stage is not None:
        statement = statement.where(ExecutionAttempt.stage.in_(("developer", "rework")))
    return (session.exec(statement).one() or 0) + 1


def record_planning_execution(session: Session, task_id: int, actor_id: int, revision: int,
                              now: datetime, contribution: str, observation: PlanningExecution | None) -> None:
    execution = ExecutionAttempt(
        task_id=task_id, actor_id=actor_id, kind="planning", stage="planning",
        responsibility="pm", attempt=revision,
        run_id=(observation and observation.run_id) or f"plan-{task_id}-revision-{revision}",
        started_at=now, finished_at=now, state="completed", contribution=contribution,
    )
    session.add(execution)
    if observation is not None:
        session.flush()
        session.add(ExecutionReport(
            execution_id=execution.id, phase="finished", recorded_at=now,
            body={**observation.model_dump(mode="json", exclude={"run_id"}), "outcome": "completed"},
        ))


def ensure_assignment_execution(session: Session, dispatch: AssignmentDispatch,
                                kind: Literal["dispatch", "worker"], *,
                                reserved_at: datetime | None = None,
                                origin_session_id: str | None = None) -> ExecutionAttempt:
    execution = session.exec(select(ExecutionAttempt).where(
        ExecutionAttempt.assignment_id == dispatch.id, ExecutionAttempt.kind == kind,
    )).one_or_none()
    if execution is not None:
        return execution

    if origin_session_id is None:
        inventory = session.get(OrchestratorSession, (dispatch.orchestrator_id, dispatch.session_key))
        origin_session_id = inventory.session_id if inventory else None
    responsibility = dispatch.responsibility.value if dispatch.responsibility else None
    stage = responsibility if kind == "worker" else "dispatch"
    if stage == "developer" and session.exec(select(Changelog.id).where(
        Changelog.task_id == dispatch.task_id, Changelog.new_status == TaskStatus.DEV_DONE,
        Changelog.old_status != TaskStatus.DEV_DONE,
    ).limit(1)).first() is not None:
        stage = "rework"
    if kind == "worker":
        state = "claimed" if dispatch.claimed_at is not None else "reserved"
        actor_id, started_at, finished_at = dispatch.worker_identity_id, dispatch.claimed_at, None
        contribution = None
    else:
        state = dispatch.idle_reason or "reserved"
        actor_id, started_at, finished_at = dispatch.orchestrator_id, reserved_at, reserved_at
        contribution = f"Dispatch returned idle ({state})" if dispatch.idle_reason else f"Reserved the {responsibility} stage"
    execution = ExecutionAttempt(
        task_id=dispatch.task_id, assignment_id=dispatch.id, actor_id=actor_id, kind=kind, stage=stage,
        responsibility=responsibility,
        attempt=_next_attempt(session, dispatch.task_id, kind, stage=stage if kind == "worker" else None),
        run_id=dispatch.run_id, session_id=origin_session_id,
        requested_capability=dispatch.minimum_capability,
        requested_effort=dispatch.reasoning_effort,
        selected_provider=dispatch.provider, selected_model=dispatch.model_id, selected_effort=dispatch.reasoning_effort,
        started_at=started_at, finished_at=finished_at, state=state, contribution=contribution,
    )
    session.add(execution)
    session.flush()
    return execution


def _report_view(event: ExecutionReport) -> ReportView:
    return ReportView(execution_id=event.execution_id, phase=event.phase, recorded_at=aware(event.recorded_at),
                      **event.body)


def record_report(session: Session, execution: ExecutionAttempt, request: DispatchReport,
                  now: datetime) -> ReportView:
    body = request.model_dump(mode="json", exclude={"phase"})
    events = list(session.exec(select(ExecutionReport).where(ExecutionReport.execution_id == execution.id)))
    for event in events:
        if event.phase == request.phase and event.body == body:
            return _report_view(event)
        if event.phase == request.phase or event.body["request_id"] == request.request_id:
            raise HTTPException(409, "Execution report already recorded with different content")
    if events and request.phase == "started":
        raise HTTPException(409, "Execution has already received a finished report")
    event = ExecutionReport(execution_id=execution.id, phase=request.phase, body=body, recorded_at=now)
    session.add(event)
    if execution.kind == "worker" and request.phase == "finished":
        execution.finished_at = now
    result = _report_view(event)
    session.commit()
    return result


def task_executions(session: Session, task_id: int) -> list[ExecutionView]:
    rows = session.exec(select(ExecutionAttempt, ExecutionReport).outerjoin(ExecutionReport).where(
        ExecutionAttempt.task_id == task_id,
    ).order_by(ExecutionAttempt.id, ExecutionReport.recorded_at, ExecutionReport.phase.desc()))
    history: dict[int, ExecutionView] = {}
    for execution, report in rows:
        if execution.id not in history:
            history[execution.id] = ExecutionView.model_validate(execution).model_copy(update={
                "started_at": aware(execution.started_at), "finished_at": aware(execution.finished_at),
            })
        if report is not None:
            history[execution.id].reports.append(_report_view(report))
    return list(history.values())
