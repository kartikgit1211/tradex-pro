"""Authentication endpoints: register, login, rotating refresh, logout, and profile."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import (
    get_current_user,
    get_db_session,
    get_runtime,
    get_user_participant_id,
    rate_limit_auth,
)
from api.runtime import TradingRuntime
from api.schemas import (
    AuthTokenResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    UserResponse,
)
from api.security import (
    client_ip,
    issue_token_pair,
    revoke_refresh_family,
    rotate_refresh_token,
    verify_password,
    write_audit_log,
)
from storage.db import transaction_scope
from storage.models import ParticipantModel, UserModel

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_auth)],
)
def register(
    body: RegisterRequest,
    request: Request,
    runtime: TradingRuntime = Depends(get_runtime),
) -> AuthTokenResponse:
    """Register a new USER account with Argon2id hashing and virtual demo INR/USD accounts."""
    ip = client_ip(request)
    user, part_id = runtime.register_user(
        email=body.email,
        username=body.username,
        password=body.password,
        ip_address=ip,
    )
    with transaction_scope(runtime.session_factory) as session:
        pair = issue_token_pair(session=session, user=user, settings=runtime.settings)
    return AuthTokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=pair.expires_in_seconds,
        user=UserResponse(
            id=user.id,
            email=user.email,
            username=user.username,
            role=user.role,
            is_active=user.is_active,
            participant_id=part_id,
        ),
    )


@router.post("/login", response_model=AuthTokenResponse, dependencies=[Depends(rate_limit_auth)])
def login(
    body: LoginRequest,
    request: Request,
    runtime: TradingRuntime = Depends(get_runtime),
) -> AuthTokenResponse:
    """Authenticate username/email + password and issue JWT + rotating refresh token."""
    ip = client_ip(request)
    ident = body.username_or_email.strip()
    with transaction_scope(runtime.session_factory) as session:
        user = session.scalars(
            select(UserModel).where(
                (UserModel.email == ident.lower()) | (UserModel.username == ident)
            )
        ).first()
        if user is None or not verify_password(body.password, user.password_hash):
            write_audit_log(
                session=session,
                actor_user_id=user.id if user else None,
                action="USER_LOGIN",
                resource_type="user",
                resource_id=ident,
                outcome="FAILED",
                ip_address=ip,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "INVALID_CREDENTIALS", "message": "Invalid credentials"},
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "USER_INACTIVE", "message": "User account is disabled"},
            )
        pair = issue_token_pair(session=session, user=user, settings=runtime.settings)
        part = session.scalars(
            select(ParticipantModel).where(ParticipantModel.user_id == user.id)
        ).first()
        write_audit_log(
            session=session,
            actor_user_id=user.id,
            action="USER_LOGIN",
            resource_type="user",
            resource_id=user.id,
            outcome="SUCCESS",
            ip_address=ip,
        )
        return AuthTokenResponse(
            access_token=pair.access_token,
            refresh_token=pair.refresh_token,
            expires_in=pair.expires_in_seconds,
            user=UserResponse(
                id=user.id,
                email=user.email,
                username=user.username,
                role=user.role,
                is_active=user.is_active,
                participant_id=part.id if part else None,
            ),
        )


@router.post("/refresh", response_model=AuthTokenResponse, dependencies=[Depends(rate_limit_auth)])
def refresh_tokens(
    body: RefreshRequest,
    request: Request,
    runtime: TradingRuntime = Depends(get_runtime),
) -> AuthTokenResponse:
    """Rotate refresh token; reuse of a previously rotated token revokes the token family."""
    ip = client_ip(request)
    with transaction_scope(runtime.session_factory) as session:
        user, pair = rotate_refresh_token(
            session=session,
            raw_refresh_token=body.refresh_token,
            settings=runtime.settings,
        )
        part = session.scalars(
            select(ParticipantModel).where(ParticipantModel.user_id == user.id)
        ).first()
        write_audit_log(
            session=session,
            actor_user_id=user.id,
            action="TOKEN_REFRESH",
            resource_type="user",
            resource_id=user.id,
            outcome="SUCCESS",
            ip_address=ip,
        )
        return AuthTokenResponse(
            access_token=pair.access_token,
            refresh_token=pair.refresh_token,
            expires_in=pair.expires_in_seconds,
            user=UserResponse(
                id=user.id,
                email=user.email,
                username=user.username,
                role=user.role,
                is_active=user.is_active,
                participant_id=part.id if part else None,
            ),
        )


@router.post("/logout", status_code=status.HTTP_200_OK)
def logout(
    body: LogoutRequest,
    request: Request,
    user: UserModel = Depends(get_current_user),
    runtime: TradingRuntime = Depends(get_runtime),
) -> dict[str, str]:
    """Revoke refresh token family and write audit log."""
    ip = client_ip(request)
    with transaction_scope(runtime.session_factory) as session:
        if body.refresh_token:
            revoke_refresh_family(
                session=session,
                raw_refresh_token=body.refresh_token,
                settings=runtime.settings,
            )
        write_audit_log(
            session=session,
            actor_user_id=user.id,
            action="USER_LOGOUT",
            resource_type="user",
            resource_id=user.id,
            outcome="SUCCESS",
            ip_address=ip,
        )
    return {"status": "logged_out"}


@router.get("/me", response_model=UserResponse)
def me(
    user: UserModel = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> UserResponse:
    """Return authenticated user's profile."""
    pid = get_user_participant_id(user, session)
    return UserResponse(
        id=user.id,
        email=user.email,
        username=user.username,
        role=user.role,
        is_active=user.is_active,
        participant_id=pid,
    )
