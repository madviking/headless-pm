"""Immutable authoritative handoffs tied to the executions that produced them."""

from datetime import datetime

from sqlalchemy import Column, Text
from sqlmodel import Field, JSON, SQLModel

from src.models.assignment import TIMESTAMP


class TaskSubmission(SQLModel, table=True):
    __tablename__ = "v2_task_submission"

    execution_id: int = Field(primary_key=True, foreign_key="v2_execution_attempt.id")
    recorded_at: datetime = Field(sa_type=TIMESTAMP)
    proof_required: bool
    proof_request: str | None = Field(default=None, sa_column=Column(Text))
    body: dict = Field(sa_column=Column(JSON, nullable=False))


class SubmissionReview(SQLModel, table=True):
    __tablename__ = "v2_submission_review"

    execution_id: int = Field(primary_key=True, foreign_key="v2_execution_attempt.id")
    submission_id: int = Field(foreign_key="v2_task_submission.execution_id", unique=True)
    recorded_at: datetime = Field(sa_type=TIMESTAMP)
    body: dict = Field(sa_column=Column(JSON, nullable=False))
