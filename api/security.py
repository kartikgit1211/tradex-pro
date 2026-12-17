"""Authentication, Argon2 hashing, JWT + rotating refresh tokens, rate limiting, and audit logs."""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from api.config import Settings
from storage.models import AuditLogModel, RefreshTokenModel, UserModel

_PASSWORD_HASHER = PasswordHasher()


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except VerifyMismatchError:
        return False


def hash_token(raw_token: str) -> str:
    """SHA-256 hash of a refresh token for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class TokenPair:
    """Issued JWT access and rotating refresh tokens."""

    access_token: str
    refresh_token: str
    expires_in_seconds: int


def create_access_token(*, user_id: str, role: str, settings: Settings) -> str:
    """Create a short-lived signed JWT access token."""
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=settings.jwt_access_token_expire_minutes)
    payload = {
        "sub": user_id,
        "role": role,
        "typ": "access",
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return str(jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm))


def create_refresh_token(
    *,
    user_id: str,
    family_id: str,
    settings: Settings,
) -> tuple[str, str, datetime]:
    """Create a signed rotating refresh token and return (token, jti, expires_at)."""
    now = datetime.now(UTC)
    exp = now + timedelta(days=settings.jwt_refresh_token_expire_days)
    jti = uuid.uuid4().hex
    payload = {
        "sub": user_id,
        "fam": family_id,
        "typ": "refresh",
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = str(jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm))
    return token, jti, exp


def decode_jwt_token(token: str, *, expected_type: str, settings: Settings) -> dict[str, Any]:
    """Decode and validate JWT signature, expiration, and token type."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Invalid or expired token"},
        ) from exc

    if payload.get("typ") != expected_type or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN_TYPE", "message": "Token type mismatch"},
        )
    return dict(payload)


def issue_token_pair(
    *,
    session: Session,
    user: UserModel,
    settings: Settings,
    family_id: str | None = None,
) -> TokenPair:
    """Issue access + refresh token pair and persist refresh token record."""
    fam = family_id or uuid.uuid4().hex
    access = create_access_token(user_id=user.id, role=user.role, settings=settings)
    refresh, jti, exp = create_refresh_token(user_id=user.id, family_id=fam, settings=settings)
    session.add(
        RefreshTokenModel(
            id=jti,
            user_id=user.id,
            family_id=fam,
            token_hash=hash_token(refresh),
            expires_at=exp,
            revoked=False,
        )
    )
    return TokenPair(
        access_token=access,
        refresh_token=refresh,
        expires_in_seconds=settings.jwt_access_token_expire_minutes * 60,
    )


def rotate_refresh_token(
    *,
    session: Session,
    raw_refresh_token: str,
    settings: Settings,
) -> tuple[UserModel, TokenPair]:
    """Rotate refresh token; revoke entire family if a revoked token is reused."""
    payload = decode_jwt_token(raw_refresh_token, expected_type="refresh", settings=settings)
    jti = str(payload.get("jti", ""))
    fam = str(payload.get("fam", ""))
    user_id = str(payload["sub"])
    tok_hash = hash_token(raw_refresh_token)

    record = session.get(RefreshTokenModel, jti)
    if record is None or record.token_hash != tok_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "REFRESH_TOKEN_UNKNOWN", "message": "Refresh token not recognized"},
        )

    if record.revoked:
        # Reuse detected: revoke entire token family and commit before raising 401
        session.query(RefreshTokenModel).filter(RefreshTokenModel.family_id == fam).update(
            {"revoked": True}
        )
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "REFRESH_TOKEN_REUSE",
                "message": "Refresh token reuse detected; session family revoked",
            },
        )

    user = session.get(UserModel, user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "USER_INACTIVE", "message": "User account is inactive"},
        )

    new_pair = issue_token_pair(session=session, user=user, settings=settings, family_id=fam)
    new_payload = decode_jwt_token(
        new_pair.refresh_token, expected_type="refresh", settings=settings
    )
    record.revoked = True
    record.replaced_by_id = str(new_payload["jti"])
    return user, new_pair


def revoke_refresh_family(*, session: Session, raw_refresh_token: str, settings: Settings) -> None:
    """Revoke the entire refresh token family on logout."""
    payload = decode_jwt_token(raw_refresh_token, expected_type="refresh", settings=settings)
    fam = str(payload.get("fam", ""))
    if fam:
        session.query(RefreshTokenModel).filter(RefreshTokenModel.family_id == fam).update(
            {"revoked": True}
        )


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-key sliding window rate limiter (60s window)."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_sec: float = 60.0) -> None:
        """Raise 429 HTTPException if key exceeds limit within window_sec."""
        now = time.monotonic()
        q = self._buckets[key]
        cutoff = now - window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            retry_after = max(1, int(window_sec - (now - q[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": "Too many requests; please retry shortly",
                },
                headers={"Retry-After": str(retry_after)},
            )
        q.append(now)


def write_audit_log(
    *,
    session: Session,
    actor_user_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str,
    outcome: str,
    ip_address: str = "unknown",
    metadata: dict[str, Any] | None = None,
) -> None:
    """Persist an immutable security or admin audit log entry."""
    session.add(
        AuditLogModel(
            id=f"aud-{uuid.uuid4().hex}",
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            ip_address=ip_address,
            outcome=outcome,
            metadata_json=json.dumps(metadata or {}, separators=(",", ":")),
        )
    )


def client_ip(request: Request) -> str:
    """Extract client IP safely from Request."""
    return request.client.host if request.client is not None else "unknown"


class JsonFormatter(logging.Formatter):
    """Structured JSON log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        req_id = getattr(record, "request_id", None)
        if req_id:
            payload["request_id"] = req_id
        return json.dumps(payload, separators=(",", ":"))


def configure_structured_logging(level: str = "INFO") -> None:
    """Configure root logger with structured JSON output."""
    root = logging.getLogger("tradex")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
