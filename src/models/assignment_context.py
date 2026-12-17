"""Additive storage for v2 instructions and task requirements."""

from sqlalchemy import Column, ForeignKeyConstraint, Text
from sqlmodel import Field, JSON, SQLModel

from src.models.identity import Responsibility


class RoleInstructions(SQLModel, table=True):
    __tablename__ = "v2_role_instructions"

    responsibility: Responsibility = Field(primary_key=True)
    version: int = Field(primary_key=True)
    instructions: str = Field(sa_column=Column(Text, nullable=False))


class IdentitySkills(SQLModel, table=True):
    # Keep historical skills available for audit without using them for eligibility.
    __tablename__ = "v2_identity_skills"

    identity_id: int = Field(foreign_key="v2_identity.id", primary_key=True)
    skills: list[str] = Field(sa_column=Column(JSON, nullable=False))


class TaskContextPolicy(SQLModel, table=True):
    __tablename__ = "v2_task_context_policy"
    __table_args__ = (
        ForeignKeyConstraint(
            ("responsibility", "instruction_version"),
            ("v2_role_instructions.responsibility", "v2_role_instructions.version"),
        ),
    )

    task_id: int = Field(foreign_key="task.id", ondelete="CASCADE", primary_key=True)
    responsibility: Responsibility = Field(primary_key=True)
    instruction_version: int
    required_skills: list[str] = Field(sa_column=Column(JSON, nullable=False))  # Historical data.
    acceptance_criteria: list[str] = Field(sa_column=Column(JSON, nullable=False))
    references: list[str] = Field(sa_column=Column(JSON, nullable=False))
