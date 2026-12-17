"""Additive storage for credential-managed backlog tasks."""

from sqlalchemy import Column, Text
from sqlmodel import Field, JSON, SQLModel


class TaskPlan(SQLModel, table=True):
    __tablename__ = "v2_task_plan"

    task_id: int = Field(primary_key=True, foreign_key="task.id")
    priority: int
    revision: int = 1
    blocker: str | None = Field(default=None, sa_column=Column(Text))


class TaskPrerequisite(SQLModel, table=True):
    __tablename__ = "v2_task_prerequisite"

    task_id: int = Field(primary_key=True, foreign_key="v2_task_plan.task_id")
    prerequisite_id: int = Field(primary_key=True, foreign_key="task.id", index=True)


class TaskModelRequirements(SQLModel, table=True):
    __tablename__ = "v2_task_model_requirements"

    task_id: int = Field(primary_key=True, foreign_key="v2_task_plan.task_id", ondelete="CASCADE")
    stages: dict[str, dict[str, str]] = Field(sa_column=Column(JSON, nullable=False))


class TaskProofRequest(SQLModel, table=True):
    __tablename__ = "v2_task_proof_request"

    task_id: int = Field(primary_key=True, foreign_key="v2_task_plan.task_id", ondelete="CASCADE")
    request: str = Field(sa_column=Column(Text, nullable=False))
