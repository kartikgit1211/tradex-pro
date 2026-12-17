"""Hypothesis property-based invariant tests for the MatchingEngine."""

from __future__ import annotations

from dataclasses import dataclass

from hypothesis import given, settings
from hypothesis import strategies as st

from engine import (
    EventType,
    MatchingEngine,
    OrderRequest,
    OrderType,
    Side,
    STPPolicy,
    TimeInForce,
    recover_from_snapshot_and_events,
    replay_events,
    take_snapshot,
)


@dataclass(frozen=True, slots=True)
class NewCmd:
    side: Side
    otype: OrderType
    tif: TimeInForce
    price: int
    qty: int
    participant: str


@dataclass(frozen=True, slots=True)
class CancelCmd:
    target_idx: int


@dataclass(frozen=True, slots=True)
class AmendCmd:
    target_idx: int
    new_price: int | None
    new_qty: int | None


SimCmd = NewCmd | CancelCmd | AmendCmd

_new_cmd = st.builds(
    NewCmd,
    side=st.sampled_from([Side.BUY, Side.SELL]),
    otype=st.sampled_from(
        [
            OrderType.LIMIT,
            OrderType.MARKET,
            OrderType.POST_ONLY,
            OrderType.ICEBERG,
        ]
    ),
    tif=st.sampled_from([TimeInForce.GTC, TimeInForce.IOC, TimeInForce.FOK, TimeInForce.DAY]),
    price=st.integers(min_value=95, max_value=105),
    qty=st.integers(min_value=1, max_value=20),
    participant=st.sampled_from(["p1", "p2", "p3"]),
)
_cancel_cmd = st.builds(CancelCmd, target_idx=st.integers(min_value=0, max_value=40))
_amend_cmd = st.builds(
    AmendCmd,
    target_idx=st.integers(min_value=0, max_value=40),
    new_price=st.one_of(st.none(), st.integers(min_value=95, max_value=105)),
    new_qty=st.one_of(st.none(), st.integers(min_value=1, max_value=25)),
)

_command_seq = st.lists(st.one_of(_new_cmd, _cancel_cmd, _amend_cmd), min_size=5, max_size=60)


def _submit_cmd(eng: MatchingEngine, oid: str, cmd: NewCmd) -> None:
    if cmd.otype is OrderType.MARKET:
        use_tif = cmd.tif if cmd.tif in (TimeInForce.IOC, TimeInForce.FOK) else TimeInForce.IOC
        use_price = None
        disp = None
    elif cmd.otype is OrderType.POST_ONLY:
        use_tif = TimeInForce.GTC
        use_price = cmd.price
        disp = None
    elif cmd.otype is OrderType.ICEBERG:
        use_tif = cmd.tif
        use_price = cmd.price
        disp = max(1, cmd.qty // 2)
    else:
        use_tif = cmd.tif
        use_price = cmd.price
        disp = None

    eng.submit_order(
        OrderRequest(
            order_id=oid,
            symbol="SIM",
            participant_id=cmd.participant,
            side=cmd.side,
            order_type=cmd.otype,
            qty=cmd.qty,
            price=use_price,
            display_qty=disp,
            tif=use_tif,
        )
    )


def _run_commands(
    commands: list[SimCmd],
    stp: STPPolicy,
) -> tuple[MatchingEngine, list[str]]:
    eng = MatchingEngine(default_stp_policy=stp, deterministic=True)
    eng.register_symbol("SIM", tick_size=1, lot_size=1)
    submitted_ids: list[str] = []

    for idx, cmd in enumerate(commands):
        if isinstance(cmd, NewCmd):
            oid = f"o-{idx}"
            _submit_cmd(eng, oid, cmd)
            submitted_ids.append(oid)
        elif isinstance(cmd, CancelCmd) and submitted_ids:
            target = submitted_ids[cmd.target_idx % len(submitted_ids)]
            eng.cancel_order("SIM", target)
        elif (
            isinstance(cmd, AmendCmd)
            and submitted_ids
            and (cmd.new_price is not None or cmd.new_qty is not None)
        ):
            target = submitted_ids[cmd.target_idx % len(submitted_ids)]
            eng.amend_order(
                symbol="SIM",
                order_id=target,
                new_price=cmd.new_price,
                new_qty=cmd.new_qty,
            )

        # Invariant 1: Book never crosses during continuous matching
        l1 = eng.get_l1("SIM")
        if l1.best_bid_price is not None and l1.best_ask_price is not None:
            assert l1.best_bid_price < l1.best_ask_price

    # Verify cancelled orders never executed AFTER cancellation
    cancelled_at_seq: dict[str, int] = {}
    for ev in eng.event_log:
        if ev.event_type is EventType.ORDER_CANCELLED:
            oid = str(ev.payload["order_id"])
            cancelled_at_seq.setdefault(oid, ev.sequence_number)
        elif ev.event_type is EventType.FILL:
            oid = str(ev.payload["order_id"])
            if oid in cancelled_at_seq:
                assert ev.sequence_number < cancelled_at_seq[oid]

    return eng, submitted_ids


@settings(max_examples=75, deadline=None)
@given(
    commands=_command_seq,
    stp=st.sampled_from(
        [
            STPPolicy.CANCEL_NEWEST,
            STPPolicy.CANCEL_OLDEST,
            STPPolicy.CANCEL_BOTH,
            STPPolicy.DECREMENT_AND_CANCEL,
        ]
    ),
)
def test_matching_invariants_and_replay_determinism(
    commands: list[SimCmd],
    stp: STPPolicy,
) -> None:
    eng1, _ = _run_commands(commands, stp)
    eng2, _ = _run_commands(commands, stp)

    # Invariant 2: Quantity conservation & executed <= submitted
    for order in eng1._all_orders.values():
        assert order.filled_qty <= order.original_qty
        assert order.filled_qty + order.cancelled_qty + order.remaining_qty == order.original_qty
        assert order.remaining_qty >= 0

    # Invariant 3: Visible L2 totals match sum of L3 resting orders
    l2 = eng1.get_l2("SIM", depth=100)
    l3 = eng1.get_l3("SIM", depth=100)
    assert sum(lvl.qty for lvl in l2.bids) == sum(o.visible_qty for o in l3.bids)
    assert sum(lvl.qty for lvl in l2.asks) == sum(o.visible_qty for o in l3.asks)

    # Invariant 4: Deterministic execution -> identical event stream
    assert [e.to_json() for e in eng1.event_log] == [e.to_json() for e in eng2.event_log]
    assert eng1.get_l2("SIM") == eng2.get_l2("SIM")

    # Invariant 5: Event-sourced replay from scratch matches live book
    replayed = replay_events([("SIM", 1, 1)], eng1.event_log, default_stp_policy=stp)
    assert replayed.get_l2("SIM", depth=100) == eng1.get_l2("SIM", depth=100)
    assert replayed.get_l3("SIM", depth=100) == eng1.get_l3("SIM", depth=100)


@settings(max_examples=40, deadline=None)
@given(commands=_command_seq)
def test_midpoint_snapshot_recovery_matches_continuous_run(
    commands: list[SimCmd],
) -> None:
    mid = len(commands) // 2
    eng = MatchingEngine(deterministic=True)
    eng.register_symbol("SIM", tick_size=1, lot_size=1)
    submitted_ids: list[str] = []

    def _apply_step(idx: int, cmd: SimCmd) -> None:
        if isinstance(cmd, NewCmd):
            oid = f"m-{idx}"
            _submit_cmd(eng, oid, cmd)
            submitted_ids.append(oid)
        elif isinstance(cmd, CancelCmd) and submitted_ids:
            eng.cancel_order("SIM", submitted_ids[cmd.target_idx % len(submitted_ids)])
        elif (
            isinstance(cmd, AmendCmd)
            and submitted_ids
            and (cmd.new_price is not None or cmd.new_qty is not None)
        ):
            eng.amend_order(
                symbol="SIM",
                order_id=submitted_ids[cmd.target_idx % len(submitted_ids)],
                new_price=cmd.new_price,
                new_qty=cmd.new_qty,
            )

    for idx, cmd in enumerate(commands[:mid]):
        _apply_step(idx, cmd)

    snap = take_snapshot(eng)

    for idx, cmd in enumerate(commands[mid:], start=mid):
        _apply_step(idx, cmd)

    later_events = [e for e in eng.event_log if e.sequence_number > snap.sequence_number]
    recovered = recover_from_snapshot_and_events(snap, later_events)

    assert recovered.get_l1("SIM") == eng.get_l1("SIM")
    assert recovered.get_l2("SIM", depth=100) == eng.get_l2("SIM", depth=100)
    assert recovered.get_l3("SIM", depth=100) == eng.get_l3("SIM", depth=100)
    for oid, o in eng._all_orders.items():
        rec_o = recovered.get_order(oid)
        assert rec_o is not None
        assert rec_o.status == o.status
        assert rec_o.remaining_qty == o.remaining_qty


@settings(max_examples=50, deadline=None)
@given(qtys=st.lists(st.integers(min_value=1, max_value=20), min_size=2, max_size=12))
def test_fifo_respected_at_single_price_level(qtys: list[int]) -> None:
    eng = MatchingEngine(deterministic=True)
    eng.register_symbol("SIM", tick_size=1, lot_size=1)
    for i, q in enumerate(qtys):
        eng.submit_order(
            OrderRequest(f"ask-{i}", "SIM", f"maker-{i}", Side.SELL, OrderType.LIMIT, q, price=100)
        )

    total = sum(qtys)
    sweep_qty = max(1, total // 2)
    res = eng.submit_order(
        OrderRequest(
            "sweep", "SIM", "taker", Side.BUY, OrderType.MARKET, sweep_qty, tif=TimeInForce.IOC
        )
    )
    maker_ids = [e.payload["maker_order_id"] for e in res.events if e.event_type is EventType.TRADE]
    assert maker_ids == [f"ask-{i}" for i in range(len(maker_ids))]
    assert len(maker_ids) >= 1
