"""FastAPI application factory with CORS, structured logging, error handlers, and lifespan."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from api.config import Settings
from api.routers import (
    accounts,
    admin,
    alerts_and_markets,
    auth,
    markets,
    orders,
    simulation,
    strategies,
    stretch,
    surveillance,
    ws_routes,
)
from api.runtime import TradingRuntime
from api.security import configure_structured_logging

logger = logging.getLogger("tradex.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the TRADEX PRO FastAPI application."""
    cfg = settings or Settings()
    configure_structured_logging(cfg.log_level)
    runtime = TradingRuntime(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        sim_task: asyncio.Task[None] | None = None
        if cfg.enable_background_sim:
            sim_task = asyncio.create_task(runtime.background_sim_loop())
            runtime._sim_task = sim_task
        try:
            yield
        finally:
            if sim_task is not None:
                sim_task.cancel()
                with suppress(asyncio.CancelledError):
                    await sim_task
            runtime.db_engine.dispose()

    app = FastAPI(
        title="TRADEX PRO API",
        version="1.0.0",
        description="Research-grade electronic trading simulator REST & WebSocket API.",
        docs_url="/api/v1/docs",
        redoc_url="/api/v1/redoc",
        openapi_url="/api/v1/openapi.json",
        lifespan=lifespan,
    )
    app.state.runtime = runtime

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next: Any) -> Any:
        req_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = req_id
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        response.headers["X-Request-ID"] = req_id
        logger.info(
            f"{request.method} {request.url.path} -> {response.status_code} ({elapsed_ms:.2f}ms)",
            extra={"request_id": req_id},
        )
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None)
        detail = exc.detail
        err_body: dict[str, Any]
        if isinstance(detail, dict) and "code" in detail and "message" in detail:
            err_body = {
                "code": str(detail["code"]),
                "message": str(detail["message"]),
                "request_id": req_id,
                "details": detail.get("details", {}),
            }
        else:
            err_body = {
                "code": f"HTTP_{exc.status_code}",
                "message": str(detail),
                "request_id": req_id,
                "details": {},
            }
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": err_body},
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Invalid request payload or query parameters",
                    "request_id": req_id,
                    "details": {"errors": jsonable_encoder(exc.errors())},
                }
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None)
        logger.exception("Unhandled server exception", exc_info=exc, extra={"request_id": req_id})
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected internal error occurred",
                    "request_id": req_id,
                    "details": {},
                }
            },
        )

    @app.get("/api/v1/health", tags=["Health"])
    def health_check() -> dict[str, str | int | bool]:
        with runtime.db_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "database": "connected",
            "sim_running": runtime.sim_running,
            "sim_step_count": runtime.sim_step_count,
            "data_source": "SIMULATED",
        }

    # Mount REST v1 routers
    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(markets.router, prefix="/api/v1")
    app.include_router(orders.router, prefix="/api/v1")
    app.include_router(accounts.router, prefix="/api/v1")
    app.include_router(simulation.router, prefix="/api/v1")
    app.include_router(strategies.router, prefix="/api/v1")
    app.include_router(surveillance.router, prefix="/api/v1")
    app.include_router(admin.router, prefix="/api/v1")
    app.include_router(alerts_and_markets.router, prefix="/api/v1")
    app.include_router(stretch.router, prefix="/api/v1")

    # Mount WebSocket routes
    app.include_router(ws_routes.router)

    # Serve built React SPA at `/` when available so one host serves UI + API + WS
    dist_dir = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if (dist_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="spa")

    return app
