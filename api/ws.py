"""WebSocket connection manager with per-user private channels, market streams, and heartbeats."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import suppress
from typing import Any

from fastapi import WebSocket


class WebSocketHub:
    """Manages authenticated market and private WebSocket connections."""

    def __init__(self) -> None:
        self._market_subs: dict[str, set[WebSocket]] = defaultdict(set)
        self._private_subs: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect_market(self, symbol: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._market_subs[symbol].add(ws)

    async def disconnect_market(self, symbol: str, ws: WebSocket) -> None:
        async with self._lock:
            self._market_subs[symbol].discard(ws)

    async def connect_private(self, user_id: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._private_subs[user_id].add(ws)

    async def disconnect_private(self, user_id: str, ws: WebSocket) -> None:
        async with self._lock:
            self._private_subs[user_id].discard(ws)

    async def broadcast_market(self, symbol: str, payload: dict[str, Any]) -> None:
        """Broadcast a market data message to all active subscribers of symbol."""
        async with self._lock:
            targets = list(self._market_subs.get(symbol, ()))
        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._market_subs[symbol].discard(ws)

    async def broadcast_market_all(self, payload: dict[str, Any]) -> None:
        """Broadcast a global status message (e.g. sim_status) to all market subscribers."""
        async with self._lock:
            pairs = [(sym, list(conns)) for sym, conns in self._market_subs.items()]
        for sym, conns in pairs:
            stale: list[WebSocket] = []
            for ws in conns:
                try:
                    await ws.send_json(payload)
                except Exception:
                    stale.append(ws)
            if stale:
                async with self._lock:
                    for ws in stale:
                        self._market_subs[sym].discard(ws)

    async def send_private(self, user_id: str, payload: dict[str, Any]) -> None:
        """Send a private update strictly to the owning user's WebSocket sessions."""
        async with self._lock:
            targets = list(self._private_subs.get(user_id, ()))
        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._private_subs[user_id].discard(ws)

    async def heartbeat_loop(self, ws: WebSocket, interval_sec: float = 15.0) -> None:
        """Send periodic ping frames and read pong/keepalive until client disconnects."""
        try:
            while True:
                recv_task = asyncio.create_task(ws.receive_text())
                done, _ = await asyncio.wait({recv_task}, timeout=interval_sec)
                if recv_task in done:
                    msg = recv_task.result()
                    if msg.strip().lower() == "ping":
                        await ws.send_json({"type": "pong"})
                else:
                    recv_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await recv_task
                    await ws.send_json({"type": "ping"})
        except Exception:
            return
