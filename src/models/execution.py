"""Durable execution attempts and the observations reported by their owners."""

from datetime import datetime

from sqlalchemy import Column, Index, Text, UniqueConstraint
from sqlmodel import Field, JSON, SQLModel

from src.models.assignment import TIMESTAMP


class ExecutionAttempt(SQLModel, table=True):
    __tablename__ = "v2_execution_attempt"
    __table_args__ = (
        UniqueConstraint("assignment_id", "kind", name="uq_v2_execution_assignment_kind"),
        Index("ix_v2_execution_task_kind", "task_id", "kind"),
    )

    id: int | None = Field(default=None, primary_key=True)
    task_id: int | None = Field(default=None, foreign_key="v2_task_plan.task_id")
    assignment_id: str | None = Field(default=None, max_length=32, foreign_key="v2_assignment_dispatch.id")
    actor_id: int = Field(foreign_key="v2_identity.id")
    kind: str = Field(max_length=16)
    stage: str = Field(max_length=16)
    responsibility: str | None = Field(default=None, max_length=16)
    attempt: int
    run_id: str = Field(max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    requested_capability: str | None = Field(default=None, max_length=64)
    requested_effort: str | None = Field(default=None, max_length=64)
    selected_provider: str | None = Field(default=None, max_length=255)
    selected_model: str | None = Field(default=None, max_length=255)
    selected_effort: str | None = Field(default=None, max_length=64)
    started_at: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    finished_at: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    state: str = Field(max_length=24)
    contribution: str | None = Field(default=None, sa_column=Column(Text))


class ExecutionReport(SQLModel, table=True):
    __tablename__ = "v2_execution_report"

    execution_id: int = Field(primary_key=True, foreign_key="v2_execution_attempt.id")
    phase: str = Field(primary_key=True, max_length=8)
    body: dict = Field(sa_column=Column(JSON, nullable=False))
    recorded_at: datetime = Field(sa_type=TIMESTAMP)
