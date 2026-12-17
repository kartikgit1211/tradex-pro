"""Authenticated WebSocket routes for public market feeds and private user channels."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from api.runtime import TradingRuntime
from api.security import decode_jwt_token

router = APIRouter(tags=["WebSockets"])


async def _authenticate_ws(ws: WebSocket, runtime: TradingRuntime) -> str | None:
    """Authenticate WS via ?token= query param or first-message auth JSON."""
    token = ws.query_params.get("token")
    if token:
        try:
            payload = decode_jwt_token(token, expected_type="access", settings=runtime.settings)
            return str(payload["sub"])
        except Exception:
            await ws.close(code=status.WS_1008_POLICY_VIOLATION)
            return None

    await ws.accept()
    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=5.0)
        msg = json.loads(raw)
        if msg.get("type") == "auth" and isinstance(msg.get("token"), str):
            payload = decode_jwt_token(
                msg["token"], expected_type="access", settings=runtime.settings
            )
            return str(payload["sub"])
    except Exception:
        pass
    await ws.close(code=status.WS_1008_POLICY_VIOLATION)
    return None


@router.websocket("/ws/v1/market/{symbol}")
async def ws_market_feed(ws: WebSocket, symbol: str) -> None:
    """Stream real-time L2 book snapshots and simulation updates for a symbol."""
    runtime: TradingRuntime = ws.app.state.runtime
    sym = symbol.upper()
    if sym not in runtime.instrument_meta:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    had_query_token = bool(ws.query_params.get("token"))
    user_id = await _authenticate_ws(ws, runtime)
    if user_id is None:
        return

    if had_query_token:
        await runtime.ws_hub.connect_market(sym, ws)
    else:
        # Already accepted during first-message auth handshake
        async with runtime.ws_hub._lock:
            runtime.ws_hub._market_subs[sym].add(ws)

    try:
        await ws.send_json(runtime.build_l2_payload(sym))
        await runtime.ws_hub.heartbeat_loop(ws)
    except WebSocketDisconnect:
        pass
    finally:
        await runtime.ws_hub.disconnect_market(sym, ws)


@router.websocket("/ws/v1/private")
async def ws_private_channel(ws: WebSocket) -> None:
    """Private per-user channel for order updates, fills, account updates, and risk alerts."""
    runtime: TradingRuntime = ws.app.state.runtime
    had_query_token = bool(ws.query_params.get("token"))
    user_id = await _authenticate_ws(ws, runtime)
    if user_id is None:
        return

    if had_query_token:
        await runtime.ws_hub.connect_private(user_id, ws)
    else:
        async with runtime.ws_hub._lock:
            runtime.ws_hub._private_subs[user_id].add(ws)

    try:
        await ws.send_json({"type": "connected", "user_id": user_id})
        await runtime.ws_hub.heartbeat_loop(ws)
    except WebSocketDisconnect:
        pass
    finally:
        await runtime.ws_hub.disconnect_private(user_id, ws)
