"""v2 identity discovery using only credential-derived authorization."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlmodel import Session

from src.models.database import get_session
from src.services.identity_service import Principal, authenticate_credential


router = APIRouter(prefix="/api/v2", tags=["Identity"])


def get_principal(
    session: Annotated[Session, Depends(get_session)],
    x_api_key: Annotated[str | None, Header()] = None,
) -> Principal:
    principal = authenticate_credential(session, x_api_key or "")
    if principal is None:
        raise HTTPException(status_code=401, detail="Invalid v2 credential")
    return principal


@router.get("/identity")
def read_identity(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    return principal
