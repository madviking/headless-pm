"""Provision and authenticate v2 agents independently of legacy registration."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from secrets import compare_digest, token_hex
import re

from sqlalchemy import update
from sqlmodel import Session, select

from src.models.identity import (
    Credential, Identity, IdentityResponsibility, OrchestratorGrant, Responsibility, ResponsibilityGrant,
)
from src.models.models import Agent


CREDENTIAL_PREFIX = "hpm_v2_"
CREDENTIAL_PATTERN = re.compile(r"hpm_v2_([a-f0-9]{32})\.[a-f0-9]{64}")


@dataclass(frozen=True)
class Principal:
    identity_id: int
    name: str
    legacy_agent_id: str | None
    responsibilities: frozenset[IdentityResponsibility]


def lock_identity(session: Session, condition) -> Identity | None:
    # SQLite serializes writers before they read grants or inventory. MySQL
    # takes a row lock and the following SELECT reads the current identity.
    session.execute(update(Identity).where(condition).values(id=Identity.id))
    return session.exec(
        select(Identity).where(condition).with_for_update().execution_options(populate_existing=True)
    ).one_or_none()


def _responsibilities(session: Session, identity_id: int, *, for_update: bool = False) -> set[IdentityResponsibility]:
    statement = select(ResponsibilityGrant.responsibility).where(ResponsibilityGrant.identity_id == identity_id)
    if for_update:
        statement = statement.with_for_update()
    grants = {IdentityResponsibility(role) for role in session.exec(statement)}
    if session.get(OrchestratorGrant, identity_id, with_for_update=for_update) is not None:
        grants.add(IdentityResponsibility.ORCHESTRATOR)
    return grants


def issue_credential(
    session: Session,
    name: str,
    responsibilities: Sequence[Responsibility | IdentityResponsibility],
    legacy_agent_id: str | None = None,
) -> tuple[str, str]:
    """Issue a one-time plaintext credential and persist its digest and grants."""
    if not name or len(name) > 255 or name != name.strip():
        raise ValueError("Provide an identity name of 1–255 characters without surrounding whitespace.")
    grants = {IdentityResponsibility(value) for value in responsibilities}
    # Compare exact UTF-8 names independent of database collation.
    name_key = sha256(name.encode("utf-8")).hexdigest()
    identity = lock_identity(session, Identity.name_key == name_key)
    if identity is not None and identity.name != name:
        raise ValueError("Identity name conflicts with an existing identity.")
    existing = _responsibilities(session, identity.id, for_update=True) if identity is not None else set()
    merged = existing | grants
    orchestrator = IdentityResponsibility.ORCHESTRATOR
    if orchestrator in merged and len(merged) > 1:
        raise ValueError("The orchestrator grant requires a dedicated identity.")
    if legacy_agent_id is not None:
        legacy = session.exec(select(Agent).where(Agent.agent_id == legacy_agent_id)).one_or_none()
        if legacy is None or legacy.agent_id != legacy_agent_id:
            raise ValueError("Legacy agent ID does not exist.")
        if identity is not None and identity.legacy_agent_id != legacy.agent_id:
            raise ValueError("An existing identity's legacy link cannot be changed.")
        linked = session.exec(select(Identity).where(Identity.legacy_agent_id == legacy.agent_id)).one_or_none()
        if linked is not None and linked.id != getattr(identity, "id", None):
            raise ValueError("Legacy agent is already linked to another identity.")
    else:
        legacy = None

    if identity is None:
        identity = Identity(name=name, name_key=name_key, legacy_agent_id=legacy.agent_id if legacy else None)
        session.add(identity)
        session.flush()

    for responsibility in grants - existing:
        if responsibility == orchestrator:
            session.add(OrchestratorGrant(identity_id=identity.id))
        else:
            session.add(ResponsibilityGrant(identity_id=identity.id, responsibility=Responsibility(responsibility)))

    credential_id = token_hex(16)
    token = f"{CREDENTIAL_PREFIX}{credential_id}.{token_hex(32)}"
    session.add(Credential(id=credential_id, identity_id=identity.id, digest=sha256(token.encode()).hexdigest()))
    session.commit()
    return credential_id, token


def revoke_credential(session: Session, credential_id: str) -> None:
    credential = session.get(Credential, credential_id)
    if credential is None:
        raise ValueError("Credential ID does not exist.")
    if credential.revoked_at is None:
        credential.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.commit()


def authenticate_credential(session: Session, token: str) -> Principal | None:
    match = CREDENTIAL_PATTERN.fullmatch(token)
    if not match:
        return None
    credential = session.get(Credential, match[1])
    if (
        credential is None
        or credential.revoked_at is not None
        or not compare_digest(credential.digest, sha256(token.encode()).hexdigest())
    ):
        return None
    identity = session.get(Identity, credential.identity_id)
    if identity is None:
        return None
    return Principal(identity.id, identity.name, identity.legacy_agent_id, frozenset(_responsibilities(session, identity.id)))
