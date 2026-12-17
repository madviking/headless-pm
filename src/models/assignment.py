"""Durable dispatch outcomes and the active stage and worker ownership."""

from datetime import datetime

from sqlalchemy import Column, DateTime, Index, Text, UniqueConstraint, event
from sqlalchemy.dialects.mysql import DATETIME
from sqlmodel import Field, SQLModel

from src.models.identity import Responsibility


TIMESTAMP = DateTime().with_variant(DATETIME(fsp=6), "mysql")


class AssignmentQueue(SQLModel, table=True):
    __tablename__ = "v2_assignment_queue"

    id: int = Field(primary_key=True)


@event.listens_for(AssignmentQueue.__table__, "after_create")
def seed_assignment_queue(table, connection, **kwargs):
    connection.execute(table.insert().values(id=1))


class AssignmentDispatch(SQLModel, table=True):
    __tablename__ = "v2_assignment_dispatch"
    __table_args__ = (
        UniqueConstraint("orchestrator_id", "run_key", name="uq_v2_dispatch_run"),
        Index("ix_v2_dispatch_session", "orchestrator_id", "session_key"),
        Index("ix_v2_dispatch_contributors", "task_id", "responsibility"),
    )

    id: str = Field(primary_key=True, max_length=32)
    orchestrator_id: int = Field(foreign_key="v2_orchestrator_grant.identity_id")
    session_key: str = Field(max_length=64)
    run_key: str = Field(max_length=64)
    run_id: str = Field(max_length=128)
    idle_reason: str | None = Field(default=None, max_length=32)
    task_id: int | None = Field(default=None, foreign_key="v2_task_plan.task_id")
    responsibility: Responsibility | None = None
    worker_identity_id: int | None = Field(default=None, foreign_key="v2_identity.id")
    provider: str | None = Field(default=None, max_length=255)
    model_id: str | None = Field(default=None, max_length=255)
    minimum_capability: str | None = Field(default=None, max_length=64)
    reasoning_effort: str | None = Field(default=None, max_length=64)
    expires_at: datetime | None = Field(default=None, sa_type=TIMESTAMP)
    claimed_at: datetime | None = Field(default=None, sa_type=TIMESTAMP)


class AssignmentHold(SQLModel, table=True):
    __tablename__ = "v2_assignment_hold"

    task_id: int = Field(primary_key=True, foreign_key="v2_task_plan.task_id")
    worker_identity_id: int = Field(foreign_key="v2_identity.id", unique=True)
    dispatch_id: str = Field(foreign_key="v2_assignment_dispatch.id", max_length=32, unique=True)


class AssignmentLease(SQLModel, table=True):
    __tablename__ = "v2_assignment_lease"

    dispatch_id: str = Field(primary_key=True, foreign_key="v2_assignment_dispatch.id", max_length=32)
    token_digest: str = Field(max_length=64)
    expires_at: datetime = Field(sa_type=TIMESTAMP)


class AssignmentProgress(SQLModel, table=True):
    __tablename__ = "v2_assignment_progress"
    __table_args__ = (
        UniqueConstraint("dispatch_id", "request_key", name="uq_v2_assignment_progress_request"),
    )

    id: int | None = Field(default=None, primary_key=True)
    dispatch_id: str = Field(foreign_key="v2_assignment_dispatch.id", max_length=32)
    request_key: str = Field(max_length=64)
    action: str = Field(max_length=16)
    notes: str = Field(sa_column=Column(Text, nullable=False))
    artifact: str | None = Field(default=None, sa_column=Column(Text))
    recorded_at: datetime = Field(sa_type=TIMESTAMP)
    renewed_until: datetime | None = Field(default=None, sa_type=TIMESTAMP)


class AssignmentReconciliation(SQLModel, table=True):
    __tablename__ = "v2_assignment_reconciliation"

    dispatch_id: str = Field(primary_key=True, foreign_key="v2_assignment_dispatch.id", max_length=32)
    orchestrator_id: int = Field(primary_key=True, foreign_key="v2_orchestrator_grant.identity_id")
    session_key: str = Field(primary_key=True, max_length=64)
    state: str = Field(max_length=24)
    outcome: str = Field(max_length=24)
    recorded_at: datetime = Field(sa_type=TIMESTAMP)
    checkpoint_id: int | None = Field(default=None, foreign_key="v2_assignment_progress.id", index=True)

