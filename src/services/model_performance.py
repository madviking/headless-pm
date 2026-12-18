"""Attribute dashboard metrics to native executions and their exact handoffs."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import and_
from sqlalchemy.orm import aliased
from sqlmodel import Session, select

from src.models.enums import TaskComplexity, TaskStatus
from src.models.execution import ExecutionAttempt, ExecutionReport
from src.models.models import Task
from src.models.submission import SubmissionReview, TaskSubmission
from src.services.execution import Cost, aware


class ModelSettings(BaseModel, frozen=True):
    provider: str | None = None
    model: str | None = None
    effort: str | None = None


class GroupKey(ModelSettings):
    role: str | None
    complexity: TaskComplexity | None
    run_id: str
    date_utc: date | None


class AttemptMetrics(BaseModel):
    execution_id: int
    task_id: int | None
    assignment_id: str | None
    actor_id: int
    role: str | None
    stage: str
    attempt: int
    run_id: str
    session_id: str | None
    state: str
    reported_outcome: Literal["completed", "failed", "interrupted"] | None = None
    task_status: TaskStatus | None = None
    complexity: TaskComplexity | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_microseconds: int | None
    observed: ModelSettings
    observation_phase: Literal["started", "finished"] | None
    selected: ModelSettings
    input_tokens: int | None
    output_tokens: int | None
    cost: Cost | None
    finalized_measurements: list[Literal["input_tokens", "output_tokens", "cost"]]


class Verdict(BaseModel):
    execution_id: int
    reviewer_id: int
    verdict: Literal["approved", "rejected"]
    developer_rating: int | None
    recorded_at: datetime


class ContributionMetrics(BaseModel):
    submission_id: int
    task_id: int
    recorded_at: datetime
    first_submission: bool
    base: str
    revision: str | None
    patch_ref: str | None
    proof_ref: str | None
    review: Verdict | None


class Measurement(BaseModel):
    # Strings preserve exact aggregate integers in JavaScript.
    total: str | None
    measured_count: int
    finalized_count: int


class CurrencySpend(BaseModel):
    currency: str
    amount_microunits: str
    execution_ids: list[int]
    finalized_count: int


class ReviewerRating(BaseModel):
    reviewer_id: int
    mean: float
    rated_count: int
    review_ids: list[int]


class PerformanceGroup(GroupKey):
    execution_ids: list[int]
    first_approvals: int
    first_rejections: int
    first_verdict_count: int
    rework_count: int
    pending_review_count: int
    duration_microseconds: Measurement
    input_tokens: Measurement
    output_tokens: Measurement
    model_spend: list[CurrencySpend]
    cost_measured_count: int
    cost_finalized_count: int
    qa_ratings: list[ReviewerRating]


class TaskCost(BaseModel):
    task_id: int
    approved_submission_id: int
    approval_execution_id: int
    execution_ids: list[int]
    final_cost_count: int
    final_spend: list[CurrencySpend]
    state: Literal["complete", "partial", "mixed_currency"]


class CostPerVerifiedTask(BaseModel):
    currency: str
    amount_microunits: str
    verified_task_count: int
    average_microunits: str
    task_ids: list[int]


class HumanFeedback(BaseModel):
    state: Literal["unavailable"] = "unavailable"
    rated_count: Literal[0] = 0


class ModelPerformance(BaseModel):
    observed_groups: list[PerformanceGroup]
    selected_groups: list[PerformanceGroup]
    attempts: list[AttemptMetrics]
    contributions: list[ContributionMetrics]
    qa_ratings: list[ReviewerRating]
    human_feedback: HumanFeedback
    verified_task_costs: list[TaskCost]
    cost_per_verified_task: list[CostPerVerifiedTask]


def _settings(body, prefix):
    return ModelSettings(provider=body.get(f"{prefix}_provider"), model=body.get(f"{prefix}_model"),
                         effort=body.get(f"{prefix}_effort"))


def _attempt(execution, complexity, task_status, start, finish):
    started = start.body if start else {}
    finished = finish.body if finish else {}
    observed = _settings(finished, "observed")
    observation_phase = "finished"
    if observed == ModelSettings():
        observed = _settings(started, "observed")
        observation_phase = None if observed == ModelSettings() else "started"

    # A finished measurement supersedes a started sample. Keep the older
    # value visible when it is the only measurement, and mark it as interim.
    final_usage = finished.get("usage") or {}
    start_usage = started.get("usage") or {}
    final = {**final_usage, "cost": finished.get("cost")}
    interim = {**start_usage, "cost": started.get("cost")}
    measurements = {field: final.get(field) if final.get(field) is not None else interim.get(field)
                    for field in ("input_tokens", "output_tokens", "cost")}

    began, ended = execution.started_at, execution.finished_at
    role = execution.responsibility
    selected = ModelSettings()
    if execution.kind == "worker":
        selected = ModelSettings(provider=execution.selected_provider, model=execution.selected_model,
                                 effort=execution.selected_effort)
        duration_start, duration_end = began, ended
    elif execution.kind == "dispatch":
        # Reservation timestamps record an instantaneous scheduling event.
        # The dispatch actor's elapsed time requires its own paired reports.
        role = "orchestrator"
        duration_start = start.recorded_at if start else None
        duration_end = finish.recorded_at if finish else None
    else:
        duration_start = duration_end = None
    duration = None
    if duration_start is not None and duration_end is not None and duration_end >= duration_start:
        duration = (duration_end - duration_start) // timedelta(microseconds=1)

    return AttemptMetrics(
        execution_id=execution.id, task_id=execution.task_id, assignment_id=execution.assignment_id,
        actor_id=execution.actor_id, role=role, stage=execution.stage, attempt=execution.attempt,
        run_id=execution.run_id, session_id=execution.session_id, state=execution.state, complexity=complexity,
        task_status=task_status, reported_outcome=finished.get("outcome"),
        started_at=aware(began), finished_at=aware(ended), duration_microseconds=duration,
        observed=observed, observation_phase=observation_phase, selected=selected, **measurements,
        finalized_measurements=[field for field in measurements if final.get(field) is not None],
    )


def _measurement(attempts, field):
    values = [getattr(row, field) for row in attempts if getattr(row, field) is not None]
    finalized = (len(values) if field == "duration_microseconds"
                 else sum(field in row.finalized_measurements for row in attempts))
    return Measurement(total=str(sum(values)) if values else None,
                       measured_count=len(values), finalized_count=finalized)


def _spend(attempts, *, finalized_only=False):
    by_currency = defaultdict(list)
    for row in attempts:
        if row.cost is not None and (not finalized_only or "cost" in row.finalized_measurements):
            by_currency[row.cost.currency].append(row)
    return [
        CurrencySpend(currency=currency, amount_microunits=str(sum(row.cost.amount_microunits for row in rows)),
                      execution_ids=[row.execution_id for row in rows],
                      finalized_count=sum("cost" in row.finalized_measurements for row in rows))
        for currency, rows in sorted(by_currency.items())
    ]


def _ratings(submissions):
    scores = defaultdict(list)
    for submission in submissions:
        verdict = submission.review
        if verdict is not None and verdict.developer_rating is not None:
            scores[verdict.reviewer_id].append(verdict)
    return [
        ReviewerRating(reviewer_id=reviewer, mean=sum(row.developer_rating for row in rows) / len(rows),
                       rated_count=len(rows), review_ids=[row.execution_id for row in rows])
        for reviewer, rows in sorted(scores.items())
    ]


def _groups(attempts, submissions, *, settings_source):
    buckets = defaultdict(list)
    for row in attempts:
        key = GroupKey(role=row.role, complexity=row.complexity, run_id=row.run_id,
                       date_utc=row.started_at.date() if row.started_at else None,
                       **getattr(row, settings_source).model_dump())
        buckets[key].append(row)
    groups = []
    for key, rows in buckets.items():
        ids = [row.execution_id for row in rows]
        handed_off = [submissions[execution_id] for execution_id in ids if execution_id in submissions]
        first_verdicts = [row.review.verdict for row in handed_off if row.first_submission and row.review is not None]
        groups.append(PerformanceGroup(
            **key.model_dump(), execution_ids=ids, first_approvals=first_verdicts.count("approved"),
            first_rejections=first_verdicts.count("rejected"), first_verdict_count=len(first_verdicts),
            rework_count=sum(not row.first_submission for row in handed_off),
            pending_review_count=sum(row.review is None for row in handed_off),
            duration_microseconds=_measurement(rows, "duration_microseconds"),
            input_tokens=_measurement(rows, "input_tokens"), output_tokens=_measurement(rows, "output_tokens"),
            model_spend=_spend(rows), cost_measured_count=sum(row.cost is not None for row in rows),
            cost_finalized_count=sum("cost" in row.finalized_measurements for row in rows),
            qa_ratings=_ratings(handed_off),
        ))
    return groups


def _verified_costs(attempts, latest_submissions):
    by_task = defaultdict(list)
    for row in attempts:
        by_task[row.task_id].append(row)
    verified = []
    complete_by_currency = defaultdict(list)
    for task_id, submission in latest_submissions.items():
        if submission.review is None or submission.review.verdict != "approved":
            continue
        rows = by_task[task_id]
        spend = _spend(rows, finalized_only=True)
        measured = sum(currency.finalized_count for currency in spend)
        if measured < len(rows):
            state = "partial"
        elif len(spend) != 1:
            state = "mixed_currency"
        else:
            state = "complete"
            complete_by_currency[spend[0].currency].append((task_id, int(spend[0].amount_microunits)))

        verified.append(TaskCost(
            task_id=task_id, approved_submission_id=submission.submission_id,
            approval_execution_id=submission.review.execution_id, execution_ids=[row.execution_id for row in rows],
            final_cost_count=measured, final_spend=spend, state=state,
        ))
    averages = []
    for currency, costs in sorted(complete_by_currency.items()):
        total = sum(cost for _, cost in costs)
        averages.append(CostPerVerifiedTask(
            currency=currency, amount_microunits=str(total), verified_task_count=len(costs),
            average_microunits=f"{Decimal(total) / len(costs):.6f}", task_ids=[task for task, _ in costs],
        ))
    return verified, averages


def read_model_performance(session: Session) -> ModelPerformance:
    started = aliased(ExecutionReport)
    finished = aliased(ExecutionReport)
    # Each joined record has at most one row per execution, including the
    # authoritative verdict for a submission. One read keeps totals aligned.
    statement = (
        select(ExecutionAttempt, Task.complexity, Task.status, started, finished, TaskSubmission, SubmissionReview)
        .select_from(ExecutionAttempt)
        .outerjoin(Task, Task.id == ExecutionAttempt.task_id)
        .outerjoin(started, and_(started.execution_id == ExecutionAttempt.id, started.phase == "started"))
        .outerjoin(finished, and_(finished.execution_id == ExecutionAttempt.id, finished.phase == "finished"))
        .outerjoin(TaskSubmission, TaskSubmission.execution_id == ExecutionAttempt.id)
        .outerjoin(SubmissionReview, SubmissionReview.submission_id == TaskSubmission.execution_id)
        .order_by(ExecutionAttempt.id)
    )
    attempts = {}
    handoffs = []
    for execution, complexity, task_status, start, finish, submission, review in session.exec(statement):
        attempts[execution.id] = _attempt(execution, complexity, task_status, start, finish)
        if submission is not None:
            handoffs.append((submission, review))

    submissions = {}
    latest = {}
    # Match the handoff service's durable execution-ID order.
    for submission, review in handoffs:
        task_id = attempts[submission.execution_id].task_id
        verdict = None
        if review is not None:
            score = review.body.get("developer_rating")
            verdict = Verdict(
                execution_id=review.execution_id, reviewer_id=attempts[review.execution_id].actor_id,
                verdict=review.body["verdict"], recorded_at=aware(review.recorded_at),
                developer_rating=score if type(score) is int and 1 <= score <= 5 else None,
            )
        contribution = ContributionMetrics(
            submission_id=submission.execution_id, task_id=task_id, recorded_at=aware(submission.recorded_at),
            first_submission=task_id not in latest, base=submission.body["base"],
            revision=submission.body.get("revision"), patch_ref=submission.body.get("patch_ref"),
            proof_ref=submission.body.get("proof_ref"), review=verdict,
        )
        submissions[submission.execution_id] = latest[task_id] = contribution

    execution_metrics = list(attempts.values())
    contributions = list(submissions.values())
    verified, averages = _verified_costs(execution_metrics, latest)
    return ModelPerformance(
        observed_groups=_groups(execution_metrics, submissions, settings_source="observed"),
        selected_groups=_groups(execution_metrics, submissions, settings_source="selected"),
        attempts=execution_metrics, contributions=contributions, qa_ratings=_ratings(contributions),
        human_feedback=HumanFeedback(), verified_task_costs=verified, cost_per_verified_task=averages,
    )
