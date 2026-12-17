"""FastAPI dependencies for runtime access, DB sessions, Auth, RBAC, and rate limiting."""

from __future__ import annotations

from collections.abc import Generator

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.runtime import TradingRuntime
from api.security import client_ip, decode_jwt_token
from storage.models import ParticipantModel, UserModel

_BEARER = HTTPBearer(auto_error=False)


def get_runtime(request: Request) -> TradingRuntime:
    """Retrieve TradingRuntime attached to FastAPI app state."""
    return request.app.state.runtime  # type: ignore[no-any-return]


def get_db_session(
    runtime: TradingRuntime = Depends(get_runtime),
) -> Generator[Session, None, None]:
    """Yield a read-only/request-scoped SQLAlchemy session."""
    session = runtime.session_factory()
    try:
        yield session
    finally:
        session.close()


def rate_limit_auth(request: Request, runtime: TradingRuntime = Depends(get_runtime)) -> None:
    """Enforce auth endpoint rate limits per client IP."""
    runtime.rate_limiter.check(
        f"auth:{client_ip(request)}",
        limit=runtime.settings.rate_limit_auth_per_min,
    )


def rate_limit_api(request: Request, runtime: TradingRuntime = Depends(get_runtime)) -> None:
    """Enforce general API endpoint rate limits per client IP."""
    runtime.rate_limiter.check(
        f"api:{client_ip(request)}",
        limit=runtime.settings.rate_limit_api_per_min,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER),
    runtime: TradingRuntime = Depends(get_runtime),
    session: Session = Depends(get_db_session),
) -> UserModel:
    """Authenticate Bearer JWT access token and return active UserModel."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "NOT_AUTHENTICATED", "message": "Missing bearer token"},
        )
    payload = decode_jwt_token(
        credentials.credentials,
        expected_type="access",
        settings=runtime.settings,
    )
    user = session.get(UserModel, str(payload["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "USER_NOT_FOUND", "message": "User not found or inactive"},
        )
    return user


def get_user_participant_id(user: UserModel, session: Session) -> str:
    """Look up the HUMAN participant ID belonging to user."""
    part = session.scalars(
        select(ParticipantModel).where(ParticipantModel.user_id == user.id)
    ).first()
    if part is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PARTICIPANT_NOT_FOUND", "message": "Participant record missing"},
        )
    return part.id


def require_admin(user: UserModel = Depends(get_current_user)) -> UserModel:
    """Require ADMIN role."""
    if user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ADMIN_REQUIRED", "message": "Administrator privileges required"},
        )
    return user
