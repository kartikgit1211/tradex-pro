"""SQLAlchemy engine, Decimal-safe column type, SQLite WAL pragmas, and transactions."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import NUMERIC, String, create_engine, event, text
from sqlalchemy.engine import Dialect, Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import TypeDecorator


class Base(DeclarativeBase):
    """Base class for all TRADEX PRO ORM models."""


class ExactDecimal(TypeDecorator[Decimal]):
    """Decimal-safe SQLAlchemy column: NUMERIC(20, 8) on Postgres, exact string on SQLite."""

    impl = String(36)
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(NUMERIC(20, 8))
        return dialect.type_descriptor(String(36))

    def process_bind_param(self, value: Decimal | int | str | None, dialect: Dialect) -> Any:
        if value is None:
            return None
        if isinstance(value, float):
            raise TypeError(f"Floating-point money is forbidden in ExactDecimal: {value!r}")
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
        if dialect.name == "postgresql":
            return dec
        return str(dec)

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))


def build_engine(database_url: str = "sqlite:///./storage/tradex_pro.db") -> Engine:
    """Create SQLAlchemy Engine with SQLite WAL, foreign keys, and safe pooling."""
    is_sqlite = database_url.startswith("sqlite")
    connect_args: dict[str, Any] = {}
    kwargs: dict[str, Any] = {"future": True}

    if is_sqlite:
        connect_args["check_same_thread"] = False
        if ":memory:" in database_url:
            kwargs["poolclass"] = StaticPool
        else:
            # Ensure parent directory exists for file-backed SQLite DB
            raw_path = database_url.replace("sqlite:///", "", 1)
            if raw_path and not raw_path.startswith(":"):
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(database_url, connect_args=connect_args, **kwargs)

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn: Any, _conn_record: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys = ON")
            cur.execute("PRAGMA journal_mode = WAL")
            cur.execute("PRAGMA busy_timeout = 5000")
            cur.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create configured SQLAlchemy session factory."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def transaction_scope(
    session_factory: sessionmaker[Session],
    *,
    immediate_lock: bool = False,
) -> Generator[Session, None, None]:
    """Provide an atomic transactional scope (with BEGIN IMMEDIATE on SQLite when locking)."""
    session = session_factory()
    try:
        if immediate_lock and session.bind is not None and session.bind.dialect.name == "sqlite":
            session.execute(text("BEGIN IMMEDIATE"))
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
