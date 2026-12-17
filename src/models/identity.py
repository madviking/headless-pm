"""Additive storage for server-managed v2 identities."""

from datetime import datetime
from enum import Enum

from sqlmodel import Field, SQLModel


class Responsibility(str, Enum):
    PM = "pm"
    DEVELOPER = "developer"
    QA = "qa"


class IdentityResponsibility(str, Enum):
    PM = Responsibility.PM.value
    DEVELOPER = Responsibility.DEVELOPER.value
    QA = Responsibility.QA.value
    ORCHESTRATOR = "orchestrator"


class Identity(SQLModel, table=True):
    __tablename__ = "v2_identity"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=255)
    name_key: str = Field(max_length=64, unique=True)
    legacy_agent_id: str | None = Field(default=None, max_length=255, unique=True)


class Credential(SQLModel, table=True):
    __tablename__ = "v2_credential"

    id: str = Field(max_length=32, primary_key=True)
    identity_id: int = Field(foreign_key="v2_identity.id", index=True)
    digest: str = Field(max_length=64)
    revoked_at: datetime | None = None


class ResponsibilityGrant(SQLModel, table=True):
    __tablename__ = "v2_responsibility_grant"

    identity_id: int = Field(foreign_key="v2_identity.id", primary_key=True)
    responsibility: Responsibility = Field(primary_key=True)


class OrchestratorGrant(SQLModel, table=True):
    # Keep the existing task responsibility ENUM unchanged on MySQL.
    __tablename__ = "v2_orchestrator_grant"

    identity_id: int = Field(foreign_key="v2_identity.id", primary_key=True)
