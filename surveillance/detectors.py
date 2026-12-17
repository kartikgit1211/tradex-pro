"""Rule-based market manipulation detectors consuming MatchingEngine events."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from engine.events import EngineEvent, EventType


@dataclass(frozen=True, slots=True)
class SurveillanceRulesConfig:
    """Configurable thresholds for the five market surveillance detectors."""

    spoofing_min_qty: int = 100
    spoofing_cancel_window_ns: int = 2_000_000_000  # 2.0 seconds
    spoofing_max_fill_ratio: float = 0.10

    layering_min_levels: int = 3
    layering_min_total_qty: int = 60
    layering_window_ns: int = 5_000_000_000  # 5.0 seconds

    wash_min_qty: int = 1

    quote_stuffing_min_msgs: int = 15
    quote_stuffing_window_ns: int = 1_000_000_000  # 1.0 second

    momentum_min_trades: int = 4
    momentum_window_ns: int = 5_000_000_000  # 5.0 seconds
    momentum_min_price_move_bps: float = 50.0

    def to_dict(self) -> dict[str, int | float]:
        """Serialize configurable thresholds cleanly."""
        return {
            "spoofing_min_qty": self.spoofing_min_qty,
            "spoofing_cancel_window_ns": self.spoofing_cancel_window_ns,
            "spoofing_max_fill_ratio": self.spoofing_max_fill_ratio,
            "layering_min_levels": self.layering_min_levels,
            "layering_min_total_qty": self.layering_min_total_qty,
            "layering_window_ns": self.layering_window_ns,
            "wash_min_qty": self.wash_min_qty,
            "quote_stuffing_min_msgs": self.quote_stuffing_min_msgs,
            "quote_stuffing_window_ns": self.quote_stuffing_window_ns,
            "momentum_min_trades": self.momentum_min_trades,
            "momentum_window_ns": self.momentum_window_ns,
            "momentum_min_price_move_bps": self.momentum_min_price_move_bps,
        }


@dataclass(frozen=True, slots=True)
class SurveillanceAlert:
    """Structured market surveillance alert emitted by the rules engine."""

    alert_id: str
    event_id: str
    participant_id: str
    symbol: str
    alert_type: str  # SPOOFING | LAYERING | WASH_TRADING | QUOTE_STUFFING | MOMENTUM_IGNITION
    timestamp_ns: int
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    evidence: dict[str, Any]
    rule_name: str
    status: str = "OPEN"
    investigation_notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(slots=True)
class _TrackedOrder:
    order_id: str
    participant_id: str
    symbol: str
    side: str
    price: int | None
    original_qty: int
    accepted_ns: int
    filled_qty: int = 0
    cancelled_qty: int = 0
    accept_event_id: str = ""


def _make_alert_id(rule_name: str, event_id: str, participant_id: str, symbol: str) -> str:
    raw = f"{rule_name}|{event_id}|{participant_id}|{symbol}".encode()
    return f"alrt-{hashlib.sha1(raw).hexdigest()[:14]}"


class SurveillanceEngine:
    """Deterministic event-stream market manipulation rules engine."""

    def __init__(self, rules: SurveillanceRulesConfig | None = None) -> None:
        self.rules = rules or SurveillanceRulesConfig()

    def analyze_events(self, events: Sequence[EngineEvent]) -> list[SurveillanceAlert]:
        """Scan an ordered EngineEvent stream and return detected alerts."""
        orders: dict[str, _TrackedOrder] = {}
        alerts: list[SurveillanceAlert] = []
        seen_ids: set[str] = set()

        # State buffers for multi-event detectors
        # (participant_id, symbol, side) -> list of (cancel_ns, price, cancelled_qty, event_id, oid)
        layer_cancels: dict[tuple[str, str, str], list[tuple[int, int, int, str, str]]] = (
            defaultdict(list)
        )
        # (participant_id, symbol) -> list of (ts_ns, event_id)
        msg_bursts: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
        # (participant_id, symbol, side) -> list of (ts_ns, price, qty, event_id)
        taker_bursts: dict[
            tuple[str, str, str], list[tuple[int, int, int, str]]
        ] = defaultdict(list)
        # Opposite fills observed per (participant_id, symbol) to escalate spoofing severity
        last_opp_trade_ns: dict[tuple[str, str, str], int] = {}

        def _emit(alert: SurveillanceAlert) -> None:
            if alert.alert_id not in seen_ids:
                seen_ids.add(alert.alert_id)
                alerts.append(alert)

        for ev in events:
            p = ev.payload
            et = ev.event_type

            if et is EventType.ORDER_ACCEPTED:
                oid = str(p["order_id"])
                pid = str(p["participant_id"])
                orders[oid] = _TrackedOrder(
                    order_id=oid,
                    participant_id=pid,
                    symbol=ev.symbol,
                    side=str(p["side"]),
                    price=int(p["price"]) if p.get("price") is not None else None,
                    original_qty=int(p["qty"]),
                    accepted_ns=ev.timestamp_ns,
                    accept_event_id=ev.event_id,
                )
                self._check_quote_stuffing(
                    pid, ev.symbol, ev.timestamp_ns, ev.event_id, msg_bursts, _emit
                )

            elif et is EventType.ORDER_AMENDED:
                oid = str(p["order_id"])
                tracked = orders.get(oid)
                if tracked is not None:
                    self._check_quote_stuffing(
                        tracked.participant_id,
                        ev.symbol,
                        ev.timestamp_ns,
                        ev.event_id,
                        msg_bursts,
                        _emit,
                    )

            elif et is EventType.FILL:
                oid = str(p["order_id"])
                fill_qty = int(p["qty"])
                fill_px = int(p["price"])
                side = str(p["side"])
                pid = str(p["participant_id"])
                tracked = orders.get(oid)
                if tracked is not None:
                    tracked.filled_qty += fill_qty
                last_opp_trade_ns[(pid, ev.symbol, side)] = ev.timestamp_ns

                if p.get("liquidity_role") == "TAKER":
                    key = (pid, ev.symbol, side)
                    buf = taker_bursts[key]
                    buf.append((ev.timestamp_ns, fill_px, fill_qty, ev.event_id))
                    cutoff = ev.timestamp_ns - self.rules.momentum_window_ns
                    while buf and buf[0][0] < cutoff:
                        buf.pop(0)
                    if len(buf) >= self.rules.momentum_min_trades:
                        first_px = buf[0][1]
                        last_px = buf[-1][1]
                        move_bps = (
                            abs(last_px - first_px) / max(1, first_px) * 10_000.0
                        )
                        directional_ok = (
                            (last_px > first_px) if side == "BUY" else (last_px < first_px)
                        )
                        if directional_ok and move_bps >= self.rules.momentum_min_price_move_bps:
                            rule_name = "MOMENTUM_IGNITION_BURST_V1"
                            _emit(
                                SurveillanceAlert(
                                    alert_id=_make_alert_id(rule_name, ev.event_id, pid, ev.symbol),
                                    event_id=ev.event_id,
                                    participant_id=pid,
                                    symbol=ev.symbol,
                                    alert_type="MOMENTUM_IGNITION",
                                    timestamp_ns=ev.timestamp_ns,
                                    severity="HIGH" if move_bps >= 100.0 else "MEDIUM",
                                    rule_name=rule_name,
                                    evidence={
                                        "side": side,
                                        "taker_fills": len(buf),
                                        "start_price_ticks": first_px,
                                        "end_price_ticks": last_px,
                                        "price_move_bps": round(move_bps, 2),
                                        "window_ns": ev.timestamp_ns - buf[0][0],
                                    },
                                )
                            )
                            buf.clear()

            elif et is EventType.TRADE:
                buyer = str(p["buyer_participant_id"])
                seller = str(p["seller_participant_id"])
                t_qty = int(p["qty"])
                if buyer == seller and t_qty >= self.rules.wash_min_qty:
                    rule_name = "WASH_TRADE_SELF_CROSS_V1"
                    _emit(
                        SurveillanceAlert(
                            alert_id=_make_alert_id(rule_name, ev.event_id, buyer, ev.symbol),
                            event_id=ev.event_id,
                            participant_id=buyer,
                            symbol=ev.symbol,
                            alert_type="WASH_TRADING",
                            timestamp_ns=ev.timestamp_ns,
                            severity="CRITICAL",
                            rule_name=rule_name,
                            evidence={
                                "trade_id": p["trade_id"],
                                "qty": t_qty,
                                "price_ticks": p["price"],
                                "maker_order_id": p["maker_order_id"],
                                "taker_order_id": p["taker_order_id"],
                            },
                        )
                    )

            elif et is EventType.ORDER_CANCELLED:
                oid = str(p["order_id"])
                c_qty = int(p["cancelled_qty"])
                tracked = orders.get(oid)
                if tracked is None:
                    continue
                tracked.cancelled_qty += c_qty
                pid = tracked.participant_id
                self._check_quote_stuffing(
                    pid, ev.symbol, ev.timestamp_ns, ev.event_id, msg_bursts, _emit
                )

                lifetime_ns = ev.timestamp_ns - tracked.accepted_ns
                fill_ratio = tracked.filled_qty / max(1, tracked.original_qty)

                # 1. Spoofing detector: single large passive order rapidly cancelled unfilled
                if (
                    tracked.price is not None
                    and c_qty >= self.rules.spoofing_min_qty
                    and lifetime_ns <= self.rules.spoofing_cancel_window_ns
                    and fill_ratio <= self.rules.spoofing_max_fill_ratio
                ):
                    opp_side = "SELL" if tracked.side == "BUY" else "BUY"
                    opp_ts = last_opp_trade_ns.get((pid, ev.symbol, opp_side))
                    has_opp = (
                        opp_ts is not None
                        and abs(ev.timestamp_ns - opp_ts)
                        <= self.rules.spoofing_cancel_window_ns * 2
                    )
                    rule_name = "SPOOFING_LARGE_RAPID_CANCEL_V1"
                    _emit(
                        SurveillanceAlert(
                            alert_id=_make_alert_id(rule_name, ev.event_id, pid, ev.symbol),
                            event_id=ev.event_id,
                            participant_id=pid,
                            symbol=ev.symbol,
                            alert_type="SPOOFING",
                            timestamp_ns=ev.timestamp_ns,
                            severity="CRITICAL" if has_opp else "HIGH",
                            rule_name=rule_name,
                            evidence={
                                "order_id": oid,
                                "side": tracked.side,
                                "original_qty": tracked.original_qty,
                                "cancelled_qty": c_qty,
                                "lifetime_ms": round(lifetime_ns / 1_000_000.0, 2),
                                "opposite_execution_nearby": has_opp,
                            },
                        )
                    )

                # 2. Layering detector: multi-level same-side rapid cancellations
                if (
                    tracked.price is not None
                    and lifetime_ns <= self.rules.layering_window_ns
                    and fill_ratio <= self.rules.spoofing_max_fill_ratio
                ):
                    l_key = (pid, ev.symbol, tracked.side)
                    l_buf = layer_cancels[l_key]
                    l_buf.append((ev.timestamp_ns, tracked.price, c_qty, ev.event_id, oid))
                    l_cutoff = ev.timestamp_ns - self.rules.layering_window_ns
                    while l_buf and l_buf[0][0] < l_cutoff:
                        l_buf.pop(0)
                    distinct_prices = {item[1] for item in l_buf}
                    total_cancelled = sum(item[2] for item in l_buf)
                    if (
                        len(distinct_prices) >= self.rules.layering_min_levels
                        and total_cancelled >= self.rules.layering_min_total_qty
                    ):
                        rule_name = "LAYERING_MULTI_LEVEL_CANCEL_V1"
                        _emit(
                            SurveillanceAlert(
                                alert_id=_make_alert_id(rule_name, ev.event_id, pid, ev.symbol),
                                event_id=ev.event_id,
                                participant_id=pid,
                                symbol=ev.symbol,
                                alert_type="LAYERING",
                                timestamp_ns=ev.timestamp_ns,
                                severity="HIGH",
                                rule_name=rule_name,
                                evidence={
                                    "side": tracked.side,
                                    "distinct_price_levels": sorted(distinct_prices),
                                    "total_cancelled_qty": total_cancelled,
                                    "order_ids": [item[4] for item in l_buf],
                                },
                            )
                        )
                        l_buf.clear()

        return alerts

    def _check_quote_stuffing(
        self,
        participant_id: str,
        symbol: str,
        ts_ns: int,
        event_id: str,
        bursts: dict[tuple[str, str], list[tuple[int, str]]],
        emit_fn: Any,
    ) -> None:
        key = (participant_id, symbol)
        buf = bursts[key]
        buf.append((ts_ns, event_id))
        cutoff = ts_ns - self.rules.quote_stuffing_window_ns
        while buf and buf[0][0] < cutoff:
            buf.pop(0)
        if len(buf) >= self.rules.quote_stuffing_min_msgs:
            rule_name = "QUOTE_STUFFING_MSG_BURST_V1"
            emit_fn(
                SurveillanceAlert(
                    alert_id=_make_alert_id(rule_name, event_id, participant_id, symbol),
                    event_id=event_id,
                    participant_id=participant_id,
                    symbol=symbol,
                    alert_type="QUOTE_STUFFING",
                    timestamp_ns=ts_ns,
                    severity="HIGH",
                    rule_name=rule_name,
                    evidence={
                        "message_count": len(buf),
                        "window_ms": round((ts_ns - buf[0][0]) / 1_000_000.0, 2),
                    },
                )
            )
            buf.clear()
