"""Validate handoffs and read immutable submission and review history."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlmodel import Session, select

from src.models.execution import ExecutionAttempt
from src.models.submission import SubmissionReview, TaskSubmission
from src.services.execution import Contribution, Reference, RunID, aware


class SubmissionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: RunID
    contribution: Contribution
    base: Reference
    revision: Reference | None = None
    patch_ref: Reference | None = None
    test_results: list[Contribution] = Field(max_length=100)
    gaps: list[Contribution] = Field(max_length=100)
    proof_ref: Reference | None = None

    @model_validator(mode="after")
    def require_change(self):
        if self.revision is None and self.patch_ref is None:
            raise ValueError("Provide the exact revision or a retrievable patch reference")
        return self


DeveloperRating = Annotated[int, Field(ge=1, le=5, strict=True)]


class ReviewDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: RunID
    submission_id: Annotated[int, Field(gt=0, strict=True)]
    verdict: Literal["approved", "rejected"]
    findings: Contribution
    proof_access: Literal["verified", "inaccessible"] | None = None
    rating_comment: Contribution | None = None


class ReviewInput(ReviewDetails):
    developer_rating: DeveloperRating


class HandoffExecution(BaseModel):
    execution_id: int
    assignment_id: str
    actor_id: int
    run_id: str
    attempt: int
    recorded_at: datetime


class SubmissionView(SubmissionInput, HandoffExecution):
    proof_required: bool
    proof_request: str | None = None


class ReviewView(ReviewInput, HandoffExecution):
    pass


class HistoricalReviewView(ReviewDetails, HandoffExecution):
    developer_rating: DeveloperRating | None = None


class SubmissionHistoryEntry(SubmissionView):
    review: HistoricalReviewView | None = None


def _attribution(execution: ExecutionAttempt, recorded_at: datetime) -> HandoffExecution:
    return HandoffExecution(execution_id=execution.id, assignment_id=execution.assignment_id,
                            actor_id=execution.actor_id, run_id=execution.run_id, attempt=execution.attempt,
                            recorded_at=aware(recorded_at))


def submission_view(submission: TaskSubmission, execution: ExecutionAttempt) -> SubmissionView:
    return SubmissionView(**_attribution(execution, submission.recorded_at).model_dump(), **submission.body,
                          proof_required=submission.proof_required, proof_request=submission.proof_request)


def review_view(review: SubmissionReview, execution: ExecutionAttempt) -> ReviewView:
    return ReviewView(**_attribution(execution, review.recorded_at).model_dump(),
                      submission_id=review.submission_id, **review.body)


def _submissions_for_task(task_id: int):
    return select(TaskSubmission, ExecutionAttempt).join(ExecutionAttempt).where(
        ExecutionAttempt.task_id == task_id,
        ExecutionAttempt.kind == "worker",
    )


def latest_submission(session: Session, task_id: int) -> TaskSubmission | None:
    row = session.exec(_submissions_for_task(task_id).order_by(TaskSubmission.execution_id.desc()).limit(1)).first()
    return row[0] if row is not None else None


def task_submissions(
    session: Session, task_id: int, *, before_assignment_id: str | None = None,
) -> list[SubmissionHistoryEntry]:
    statement = _submissions_for_task(task_id)
    if before_assignment_id is not None:
        # A claimed worker can read the handoffs available when that execution was reserved.
        worker_execution = select(ExecutionAttempt.id).where(
            ExecutionAttempt.assignment_id == before_assignment_id, ExecutionAttempt.kind == "worker",
        ).correlate(None).scalar_subquery()
        statement = statement.where(TaskSubmission.execution_id < worker_execution)
    submissions = list(session.exec(statement.order_by(TaskSubmission.execution_id)))
    if not submissions:
        return []
    reviews = {
        review.submission_id: HistoricalReviewView(
            **_attribution(execution, review.recorded_at).model_dump(),
            submission_id=review.submission_id, **review.body,
        )
        for review, execution in session.exec(
            select(SubmissionReview, ExecutionAttempt)
            .join(ExecutionAttempt, SubmissionReview.execution_id == ExecutionAttempt.id)
            .join(TaskSubmission, SubmissionReview.submission_id == TaskSubmission.execution_id)
            .where(TaskSubmission.execution_id.in_([submission.execution_id for submission, _ in submissions]))
        )
    }
    return [
        SubmissionHistoryEntry(**submission_view(submission, execution).model_dump(),
                               review=reviews.get(submission.execution_id))
        for submission, execution in submissions
    ]


def validate_proof_review(submission: TaskSubmission, request: ReviewInput) -> None:
    has_proof = submission.body["proof_ref"] is not None
    if has_proof != (request.proof_access is not None):
        raise HTTPException(422, "Report proof access if the submission includes proof")
    if request.verdict == "approved" and request.proof_access == "inaccessible":
        raise HTTPException(422, "Inaccessible proof requires rejection")
