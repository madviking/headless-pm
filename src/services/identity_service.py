"""Provision and authenticate v2 agents independently of legacy registration."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from secrets import compare_digest, token_hex
import re

from sqlmodel import Session, select

from src.models.identity import Credential, Identity, Responsibility, ResponsibilityGrant
from src.models.models import Agent


CREDENTIAL_PREFIX = "hpm_v2_"
CREDENTIAL_PATTERN = re.compile(r"hpm_v2_([a-f0-9]{32})\.[a-f0-9]{64}")


@dataclass(frozen=True)
class Principal:
    identity_id: int
    name: str
    legacy_agent_id: str | None
    responsibilities: frozenset[Responsibility]


def issue_credential(
    session: Session,
    name: str,
    responsibilities: list[Responsibility],
    legacy_agent_id: str | None = None,
) -> tuple[str, str]:
    """Issue a one-time plaintext credential and persist its digest and grants."""
    if not name or len(name) > 255 or name != name.strip():
        raise ValueError("Provide an identity name of 1–255 characters without surrounding whitespace.")
    grants = {Responsibility(value) for value in responsibilities}
    # Compare exact UTF-8 names independent of database collation.
    name_key = sha256(name.encode("utf-8")).hexdigest()
    identity = session.exec(select(Identity).where(Identity.name_key == name_key)).one_or_none()
    if identity is not None and identity.name != name:
        raise ValueError("Identity name conflicts with an existing identity.")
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

    for responsibility in grants:
        key = (identity.id, responsibility)
        if session.get(ResponsibilityGrant, key) is None:
            session.add(ResponsibilityGrant(identity_id=identity.id, responsibility=responsibility))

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
    grants = session.exec(
        select(ResponsibilityGrant.responsibility).where(ResponsibilityGrant.identity_id == identity.id)
    )
    return Principal(identity.id, identity.name, identity.legacy_agent_id, frozenset(grants))
