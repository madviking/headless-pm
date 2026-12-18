"""Read-only dashboard projection of v2 inventory, ownership and attempt history."""

from collections import defaultdict
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import aliased
from sqlmodel import Field, Session, select

from src.models.assignment import (
    AssignmentDispatch, AssignmentHold, AssignmentLease, AssignmentProgress, AssignmentReconciliation,
)
from src.models.execution import ExecutionAttempt, ExecutionReport
from src.models.identity import Responsibility
from src.models.orchestrator import OrchestratorSession
from src.models.submission import SubmissionReview, TaskSubmission
from src.services.execution import aware
from src.services.orchestrator_inventory import INVENTORY_TTL, LaunchableModel


DEFAULT_ACTIVITY_LIMIT = 25
MAX_ACTIVITY_LIMIT = 100
MODEL_LIMIT = 25
EFFORT_LIMIT = 16
TERMINAL_STATES = ("submitted", "approved", "rejected", "blocked", "lost_child", "lost_launch")

ActivityState = Literal["reserved", "claimed", "expired", "finished", "unknown"]
InventoryState = Literal["live", "expired", "unknown"]


class AdvertisedModel(LaunchableModel):
    efforts_truncated: bool


class SessionActivity(BaseModel):
    orchestrator_id: int
    session_id: str
    provider: str
    refreshed_at: datetime
    expires_at: datetime
    advertised_slots: int
    available_slots: int
    models: list[AdvertisedModel]
    models_truncated: bool


class ActivityObservation(BaseModel):
    phase: str
    observed_provider: str | None
    observed_model: str | None
    observed_effort: str | None


class AttemptActivity(BaseModel):
    orchestrator_id: int
    session_id: str | None
    session_state: InventoryState
    run_id: str
    assignment_id: str
    task_id: int
    responsibility: Responsibility | None
    actor_id: int | None
    execution_id: int | None
    attempt: int | None
    stage: str | None
    state: ActivityState
    execution_state: str | None
    reserved_at: datetime | None
    claimed_at: datetime | None
    expires_at: datetime | None
    finished_at: datetime | None
    submission_id: int | None
    review_id: int | None
    requested_capability: str | None
    requested_effort: str | None
    selected_provider: str | None
    selected_model: str | None
    selected_effort: str | None
    observations: list[ActivityObservation] = Field(default_factory=list)
    last_progress_at: datetime | None = None
    last_progress_kind: str | None = None
    independent_review_id: int | None = None
    verdict: Literal["approved", "rejected"] | None = None


class ActivityCounts(BaseModel):
    live_sessions: int
    expired_sessions: int
    reservations: int
    active_claims: int
    expired_holds: int
    unknown_holds: int
    finished_attempts: int
    unknown_attempts: int


class AgentActivity(BaseModel):
    observed_at: datetime
    limit: int
    capacity_state: Literal["live", "unknown"]
    counts: ActivityCounts
    sessions: list[SessionActivity]
    holds: list[AttemptActivity]
    recent_attempts: list[AttemptActivity]


def _session_activity(inventory: OrchestratorSession, occupied: int) -> SessionActivity:
    models = [
        AdvertisedModel(
            model_id=model["model_id"], capability=model["capability"],
            reasoning_efforts=model["reasoning_efforts"][:EFFORT_LIMIT],
            efforts_truncated=len(model["reasoning_efforts"]) > EFFORT_LIMIT,
        )
        for model in inventory.models[:MODEL_LIMIT]
    ]
    return SessionActivity(
        orchestrator_id=inventory.identity_id, session_id=inventory.session_id, provider=inventory.provider,
        refreshed_at=aware(inventory.refreshed_at), expires_at=aware(inventory.refreshed_at + INVENTORY_TTL),
        advertised_slots=inventory.available_concurrency,
        available_slots=max(0, inventory.available_concurrency - occupied),
        models=models, models_truncated=len(inventory.models) > MODEL_LIMIT,
    )


def read_agent_activity(
    session: Session, observed_at: datetime, orchestrator_id: int | None, limit: int,
) -> AgentActivity:
    cutoff = observed_at - INVENTORY_TTL
    inventory = OrchestratorSession
    dispatch = AssignmentDispatch
    worker = aliased(ExecutionAttempt)
    dispatch_event = aliased(ExecutionAttempt)
    hold = AssignmentHold
    lease = AssignmentLease

    # Slot occupancy uses the same originating/adopted holds as the dispatcher.
    # Recovery and model eligibility are separate from physical slot occupancy.
    adopted = select(AssignmentReconciliation.dispatch_id).where(
        AssignmentReconciliation.dispatch_id == dispatch.id,
        AssignmentReconciliation.orchestrator_id == inventory.identity_id,
        AssignmentReconciliation.session_key == inventory.session_key,
    ).correlate(dispatch, inventory).exists()
    occupied = select(func.count()).select_from(hold).join(dispatch, dispatch.id == hold.dispatch_id).where(
        dispatch.orchestrator_id == inventory.identity_id,
        or_(dispatch.session_key == inventory.session_key, adopted),
    ).correlate(inventory).scalar_subquery()
    inventory_scope = [] if orchestrator_id is None else [inventory.identity_id == orchestrator_id]
    current = inventory.refreshed_at > cutoff
    inventory_totals = dict(
        (live, count) for live, count in session.exec(
            select(current, func.count()).where(*inventory_scope).group_by(current)
        )
    )
    sessions = [
        _session_activity(row, occupancy)
        for row, occupancy in session.exec(
            select(inventory, occupied).where(*inventory_scope, current)
            .order_by(inventory.refreshed_at.desc(), inventory.identity_id, inventory.session_key)
            .limit(limit)
        )
    ]

    expiry = case(
        (dispatch.claimed_at.is_not(None), lease.expires_at),
        else_=dispatch.expires_at,
    ).label("expires_at")
    active_hold = hold.dispatch_id.is_not(None)
    state = case(
        (and_(active_hold, dispatch.claimed_at.is_(None), lease.dispatch_id.is_(None), expiry <= observed_at),
         "expired"),
        (and_(active_hold, dispatch.claimed_at.is_not(None), lease.expires_at <= observed_at), "expired"),
        (and_(active_hold, dispatch.claimed_at.is_(None), lease.dispatch_id.is_(None), expiry > observed_at),
         "reserved"),
        (and_(active_hold, dispatch.claimed_at.is_not(None), lease.expires_at > observed_at), "claimed"),
        (and_(hold.dispatch_id.is_(None), worker.state.in_(TERMINAL_STATES)), "finished"),
        else_="unknown",
    ).label("state")
    activity_scope = [dispatch.task_id.is_not(None)]
    if orchestrator_id is not None:
        activity_scope.append(dispatch.orchestrator_id == orchestrator_id)
    # One row per durable assignment. Joining event reports or acknowledgements here
    # would multiply rows and make replayed requests look like extra workers.
    assignments = (
        select(dispatch.id)
        .outerjoin(hold, hold.dispatch_id == dispatch.id)
        .outerjoin(lease, lease.dispatch_id == dispatch.id)
        .outerjoin(worker, and_(worker.assignment_id == dispatch.id, worker.kind == "worker"))
        .where(*activity_scope)
    )
    totals = {
        (held, status): count for held, status, count in session.execute(
            assignments.with_only_columns(active_hold, state, func.count(), maintain_column_froms=True)
            .group_by(active_hold, state)
        )
    }

    progress = aliased(AssignmentProgress)
    latest_progress_id = select(AssignmentProgress.id).where(
        AssignmentProgress.dispatch_id == dispatch.id,
    ).order_by(AssignmentProgress.recorded_at.desc(), AssignmentProgress.id.desc()).limit(1).correlate(
        dispatch,
    ).scalar_subquery()
    rows = (
        assignments.with_only_columns(
            dispatch.id.label("assignment_id"), dispatch.orchestrator_id, dispatch.run_id, dispatch.task_id,
            dispatch.responsibility, dispatch.worker_identity_id.label("actor_id"), dispatch.claimed_at,
            func.coalesce(inventory.session_id, dispatch_event.session_id).label("session_id"), inventory.refreshed_at,
            dispatch_event.started_at.label("reserved_at"), worker.id.label("execution_id"), worker.attempt,
            worker.stage, worker.state.label("execution_state"), worker.finished_at,
            func.coalesce(TaskSubmission.execution_id, SubmissionReview.submission_id).label("submission_id"),
            SubmissionReview.execution_id.label("review_id"), expiry, state,
            dispatch.minimum_capability.label("requested_capability"), dispatch.reasoning_effort.label("requested_effort"),
            dispatch.provider.label("selected_provider"), dispatch.model_id.label("selected_model"),
            dispatch.reasoning_effort.label("selected_effort"), progress.recorded_at.label("progress_at"),
            progress.action.label("progress_action"), maintain_column_froms=True,
        )
        .outerjoin(inventory, and_(
            inventory.identity_id == dispatch.orchestrator_id, inventory.session_key == dispatch.session_key,
        ))
        .outerjoin(dispatch_event, and_(dispatch_event.assignment_id == dispatch.id, dispatch_event.kind == "dispatch"))
        .outerjoin(TaskSubmission, TaskSubmission.execution_id == worker.id)
        .outerjoin(SubmissionReview, SubmissionReview.execution_id == worker.id)
        .outerjoin(progress, progress.id == latest_progress_id)
        .order_by(worker.id.desc(), dispatch.id)
        .limit(limit)
    )

    held_rows = session.execute(rows.where(active_hold)).mappings().all()
    history_rows = session.execute(rows.where(hold.dispatch_id.is_(None))).mappings().all()
    bounded_rows = [*held_rows, *history_rows]
    execution_ids = {row["execution_id"] for row in bounded_rows if row["execution_id"] is not None}
    submission_ids = {row["submission_id"] for row in bounded_rows if row["submission_id"] is not None}
    reports = defaultdict(list)
    if execution_ids:
        for report in session.exec(select(ExecutionReport).where(
            ExecutionReport.execution_id.in_(execution_ids),
        ).order_by(ExecutionReport.recorded_at, ExecutionReport.phase.desc())):
            reports[report.execution_id].append(report)
    reviews = {}
    if submission_ids:
        visible_reviews = select(SubmissionReview).join(
            ExecutionAttempt, ExecutionAttempt.id == SubmissionReview.execution_id,
        ).join(AssignmentDispatch, AssignmentDispatch.id == ExecutionAttempt.assignment_id).where(
            SubmissionReview.submission_id.in_(submission_ids),
        )
        if orchestrator_id is not None:
            visible_reviews = visible_reviews.where(AssignmentDispatch.orchestrator_id == orchestrator_id)
        reviews = {review.submission_id: review for review in session.exec(visible_reviews)}

    def attempts(activity_rows) -> list[AttemptActivity]:
        result = []
        for row in activity_rows:
            fields = dict(row)
            refreshed_at = fields.pop("refreshed_at")
            progress_at = fields.pop("progress_at")
            progress_action = fields.pop("progress_action")
            events = reports.get(fields["execution_id"], ())
            progress_events = [
                (fields["finished_at"], fields["execution_state"]), (progress_at, progress_action),
                *((event.recorded_at, f"{event.phase}_report") for event in events),
                (fields["claimed_at"], "claimed"), (fields["reserved_at"], "reserved"),
            ]
            last_at, last_kind = max(
                ((at, kind) for at, kind in progress_events if at is not None),
                key=lambda event: event[0], default=(None, None),
            )
            session_state = "unknown"
            if refreshed_at is not None:
                session_state = "live" if refreshed_at > cutoff else "expired"
            for name in ("reserved_at", "claimed_at", "expires_at", "finished_at"):
                fields[name] = aware(fields[name])
            review = reviews.get(fields["submission_id"])
            result.append(AttemptActivity(
                session_state=session_state, last_progress_at=aware(last_at), last_progress_kind=last_kind,
                observations=[ActivityObservation(
                    phase=event.phase, observed_provider=event.body.get("observed_provider"),
                    observed_model=event.body.get("observed_model"), observed_effort=event.body.get("observed_effort"),
                ) for event in events if any(event.body.get(key) for key in (
                    "observed_provider", "observed_model", "observed_effort",
                ))],
                independent_review_id=review.execution_id if review else None,
                verdict=review.body["verdict"] if review else None,
                **fields,
            ))
        return result

    return AgentActivity(
        observed_at=aware(observed_at), limit=limit, capacity_state="live" if sessions else "unknown",
        counts=ActivityCounts(
            live_sessions=inventory_totals.get(True, 0), expired_sessions=inventory_totals.get(False, 0),
            reservations=totals.get((True, "reserved"), 0), active_claims=totals.get((True, "claimed"), 0),
            expired_holds=totals.get((True, "expired"), 0), unknown_holds=totals.get((True, "unknown"), 0),
            finished_attempts=totals.get((False, "finished"), 0), unknown_attempts=totals.get((False, "unknown"), 0),
        ),
        sessions=sessions, holds=attempts(held_rows), recent_attempts=attempts(history_rows),
    )
