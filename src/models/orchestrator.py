"""Durable v2 session inventories."""

from datetime import datetime

from sqlalchemy import Column, DateTime, Index
from sqlalchemy.dialects.mysql import DATETIME
from sqlmodel import Field, JSON, SQLModel


class OrchestratorSession(SQLModel, table=True):
    __tablename__ = "v2_orchestrator_session"
    __table_args__ = (
        Index("ix_v2_orchestrator_session_identity_refreshed", "identity_id", "refreshed_at"),
    )

    identity_id: int = Field(foreign_key="v2_orchestrator_grant.identity_id", primary_key=True)
    session_key: str = Field(max_length=64, primary_key=True)
    session_id: str = Field(max_length=128)
    host: str = Field(max_length=255)
    provider: str = Field(max_length=255)
    available_concurrency: int
    models: list[dict] = Field(sa_column=Column(JSON, nullable=False))
    refreshed_at: datetime = Field(sa_type=DateTime().with_variant(DATETIME(fsp=6), "mysql"))
