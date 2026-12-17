"""Comprehensive unit, concurrency, and event-recovery tests for MatchingEngine."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from engine import (
    AmendPolicy,
    ConcurrentMatchingEngine,
    EventType,
    MatchingEngine,
    OrderRequest,
    OrderStatus,
    OrderType,
    Side,
    STPPolicy,
    SymbolNotRegisteredError,
    TimeInForce,
    read_events_jsonl,
    recover_from_snapshot_and_events,
    replay_events,
    take_snapshot,
    write_events_jsonl,
)


def _engine(
    *,
    stp: STPPolicy = STPPolicy.CANCEL_NEWEST,
    amend: AmendPolicy = AmendPolicy.STANDARD_FIFO,
) -> MatchingEngine:
    eng = MatchingEngine(default_stp_policy=stp, amend_policy=amend)
    eng.register_symbol("AAPL", tick_size=1, lot_size=1)
    return eng


def test_price_time_priority_and_multi_level_sweep() -> None:
    eng = _engine()
    eng.submit_order(
        OrderRequest("s1", "AAPL", "maker1", Side.SELL, OrderType.LIMIT, 50, price=101)
    )
    eng.submit_order(
        OrderRequest("s2", "AAPL", "maker2", Side.SELL, OrderType.LIMIT, 50, price=101)
    )
    eng.submit_order(
        OrderRequest("s3", "AAPL", "maker3", Side.SELL, OrderType.LIMIT, 100, price=102)
    )

    # Buy 120 market: fills s1(50 @101), s2(50 @101), s3(20 @102) -> FIFO + price priority
    res = eng.submit_order(
        OrderRequest("b1", "AAPL", "taker", Side.BUY, OrderType.MARKET, 120, tif=TimeInForce.IOC)
    )
    assert res.status == OrderStatus.FILLED.value
    trades = [e for e in res.events if e.event_type is EventType.TRADE]
    assert [
        (t.payload["maker_order_id"], t.payload["price"], t.payload["qty"]) for t in trades
    ] == [
        ("s1", 101, 50),
        ("s2", 101, 50),
        ("s3", 102, 20),
    ]
    assert eng.get_order("s1").status is OrderStatus.FILLED  # type: ignore[union-attr]
    assert eng.get_order("s2").status is OrderStatus.FILLED  # type: ignore[union-attr]
    s3 = eng.get_order("s3")
    assert s3 is not None and s3.status is OrderStatus.PARTIALLY_FILLED and s3.remaining_qty == 80
    l1 = eng.get_l1("AAPL")
    assert l1.best_ask_price == 102 and l1.best_ask_qty == 80
    assert l1.best_bid_price is None


def test_limit_ioc_fok_day_and_post_only() -> None:
    eng = _engine()
    eng.submit_order(
        OrderRequest(
            "s1", "AAPL", "m1", Side.SELL, OrderType.LIMIT, 40, price=100, tif=TimeInForce.DAY
        )
    )

    # POST_ONLY crossing is rejected
    po = eng.submit_order(
        OrderRequest("po1", "AAPL", "m2", Side.BUY, OrderType.POST_ONLY, 10, price=100)
    )
    assert po.status == OrderStatus.REJECTED.value

    # FOK requiring 50 when only 40 available is rejected with zero fills
    fok_fail = eng.submit_order(
        OrderRequest(
            "fok1", "AAPL", "t1", Side.BUY, OrderType.LIMIT, 50, price=100, tif=TimeInForce.FOK
        )
    )
    assert fok_fail.status == OrderStatus.REJECTED.value
    assert eng.get_l1("AAPL").best_ask_qty == 40

    # FOK for 40 fills completely
    fok_ok = eng.submit_order(
        OrderRequest(
            "fok2", "AAPL", "t1", Side.BUY, OrderType.LIMIT, 40, price=100, tif=TimeInForce.FOK
        )
    )
    assert fok_ok.status == OrderStatus.FILLED.value

    # IOC against empty book cancels remainder without resting
    ioc = eng.submit_order(
        OrderRequest(
            "ioc1", "AAPL", "t1", Side.BUY, OrderType.LIMIT, 25, price=100, tif=TimeInForce.IOC
        )
    )
    assert ioc.status == OrderStatus.CANCELLED.value
    assert eng.get_l1("AAPL").best_bid_price is None

    # DAY expiry expires resting DAY orders
    eng.submit_order(
        OrderRequest(
            "day1", "AAPL", "m1", Side.BUY, OrderType.LIMIT, 15, price=99, tif=TimeInForce.DAY
        )
    )
    exp_events = eng.expire_day_orders("AAPL")
    assert any(e.event_type is EventType.ORDER_EXPIRED for e in exp_events)
    assert eng.get_order("day1").status is OrderStatus.EXPIRED  # type: ignore[union-attr]
    assert eng.get_l1("AAPL").best_bid_price is None


def test_iceberg_hides_reserve_and_loses_priority_on_replenish() -> None:
    eng = _engine()
    # Iceberg: 100 total, 20 visible at 100
    eng.submit_order(
        OrderRequest(
            "ice1", "AAPL", "m1", Side.SELL, OrderType.ICEBERG, 100, price=100, display_qty=20
        )
    )
    # Normal limit behind it at 100 for 30
    eng.submit_order(OrderRequest("lim1", "AAPL", "m2", Side.SELL, OrderType.LIMIT, 30, price=100))

    l2 = eng.get_l2("AAPL")
    assert l2.asks[0].qty == 50  # 20 visible + 30 normal
    assert l2.asks[0].order_count == 2

    # Buy 25: takes 20 from ice1 (replenishes to tail!), then 5 from lim1!
    res = eng.submit_order(
        OrderRequest(
            "b1", "AAPL", "t1", Side.BUY, OrderType.LIMIT, 25, price=100, tif=TimeInForce.IOC
        )
    )
    trades = [e for e in res.events if e.event_type is EventType.TRADE]
    assert [(t.payload["maker_order_id"], t.payload["qty"]) for t in trades] == [
        ("ice1", 20),
        ("lim1", 5),
    ]
    # L3 should now show lim1 (25) ahead of replenished ice1 (20)
    l3 = eng.get_l3("AAPL")
    assert [(o.order_id, o.visible_qty) for o in l3.asks] == [("lim1", 25), ("ice1", 20)]
    l2_after = eng.get_l2("AAPL")
    assert l2_after.asks[0].qty == 45


def test_stop_and_stop_limit_cascade_trigger() -> None:
    eng = _engine()
    # Resting liquidity on both sides
    eng.submit_order(OrderRequest("ask1", "AAPL", "m1", Side.SELL, OrderType.LIMIT, 50, price=105))
    eng.submit_order(OrderRequest("ask2", "AAPL", "m1", Side.SELL, OrderType.LIMIT, 50, price=110))
    eng.submit_order(OrderRequest("bid1", "AAPL", "m2", Side.BUY, OrderType.LIMIT, 50, price=95))

    # Buy STOP at 105 (triggers on trade >= 105), and buy STOP_LIMIT at 110 limit 112
    eng.submit_order(
        OrderRequest(
            "stp1", "AAPL", "t1", Side.BUY, OrderType.STOP, 50, stop_price=105, tif=TimeInForce.IOC
        )
    )
    eng.submit_order(
        OrderRequest(
            "stplim1",
            "AAPL",
            "t2",
            Side.BUY,
            OrderType.STOP_LIMIT,
            50,
            price=112,
            stop_price=110,
        )
    )
    # Stops are not in L2 book before trigger
    assert len(eng.get_l2("AAPL").bids) == 1

    # Small buy at 105 triggers stp1 -> sweeps ask1(40@105)+ask2(10@110) -> triggers stplim1
    # stplim1 fills remaining 40@110 on ask2 and rests 10@112 on bid book
    res = eng.submit_order(
        OrderRequest("b_trig", "AAPL", "t3", Side.BUY, OrderType.LIMIT, 10, price=105)
    )
    triggered_ids = [
        e.payload["order_id"] for e in res.events if e.event_type is EventType.STOP_TRIGGERED
    ]
    assert triggered_ids == ["stp1", "stplim1"]
    assert eng.get_order("stp1").filled_qty == 50  # type: ignore[union-attr]
    assert eng.get_order("stplim1").filled_qty == 40  # type: ignore[union-attr]
    assert eng.get_l1("AAPL").best_bid_price == 112
    assert eng.get_l1("AAPL").best_bid_qty == 10


@pytest.mark.parametrize(
    ("policy", "expected_s1_status", "expected_s2_status", "expected_b_status"),
    [
        (STPPolicy.CANCEL_NEWEST, OrderStatus.OPEN, OrderStatus.OPEN, OrderStatus.CANCELLED),
        (STPPolicy.CANCEL_OLDEST, OrderStatus.CANCELLED, OrderStatus.FILLED, OrderStatus.FILLED),
        (STPPolicy.CANCEL_BOTH, OrderStatus.CANCELLED, OrderStatus.OPEN, OrderStatus.CANCELLED),
    ],
)
def test_stp_policies(
    policy: STPPolicy,
    expected_s1_status: OrderStatus,
    expected_s2_status: OrderStatus,
    expected_b_status: OrderStatus,
) -> None:
    eng = _engine(stp=policy)
    eng.submit_order(OrderRequest("s1", "AAPL", "same", Side.SELL, OrderType.LIMIT, 10, price=100))
    eng.submit_order(OrderRequest("s2", "AAPL", "other", Side.SELL, OrderType.LIMIT, 10, price=100))

    eng.submit_order(OrderRequest("b1", "AAPL", "same", Side.BUY, OrderType.LIMIT, 10, price=100))
    assert eng.get_order("s1").status is expected_s1_status  # type: ignore[union-attr]
    assert eng.get_order("s2").status is expected_s2_status  # type: ignore[union-attr]
    assert eng.get_order("b1").status is expected_b_status  # type: ignore[union-attr]


def test_stp_decrement_and_cancel() -> None:
    eng = _engine(stp=STPPolicy.DECREMENT_AND_CANCEL)
    eng.submit_order(OrderRequest("s1", "AAPL", "same", Side.SELL, OrderType.LIMIT, 30, price=100))
    eng.submit_order(OrderRequest("s2", "AAPL", "other", Side.SELL, OrderType.LIMIT, 15, price=100))

    eng.submit_order(OrderRequest("b1", "AAPL", "same", Side.BUY, OrderType.LIMIT, 20, price=100))
    s1 = eng.get_order("s1")
    b1 = eng.get_order("b1")
    assert s1 is not None and s1.remaining_qty == 10 and s1.cancelled_qty == 20
    assert b1 is not None and b1.status is OrderStatus.CANCELLED and b1.cancelled_qty == 20
    assert eng.get_l1("AAPL").best_ask_qty == 25  # 10 + 15


def test_cancel_and_amend_priority_rules() -> None:
    eng = _engine()
    eng.submit_order(OrderRequest("b1", "AAPL", "p1", Side.BUY, OrderType.LIMIT, 50, price=100))
    eng.submit_order(OrderRequest("b2", "AAPL", "p2", Side.BUY, OrderType.LIMIT, 50, price=100))
    eng.submit_order(OrderRequest("b3", "AAPL", "p3", Side.BUY, OrderType.LIMIT, 50, price=100))

    # Cancel middle node (O(1) unlink)
    c_res = eng.cancel_order("AAPL", "b2")
    assert c_res.status == OrderStatus.CANCELLED.value
    assert [(o.order_id, o.visible_qty) for o in eng.get_l3("AAPL").bids] == [
        ("b1", 50),
        ("b3", 50),
    ]

    # Cancelled order never executes
    eng.submit_order(OrderRequest("b4", "AAPL", "p4", Side.BUY, OrderType.LIMIT, 50, price=100))

    # Decrease b1 qty -> keeps FIFO priority ahead of b3
    a1 = eng.amend_order(symbol="AAPL", order_id="b1", new_qty=30)
    assert a1.reject_reason is None
    assert [(o.order_id, o.visible_qty) for o in eng.get_l3("AAPL").bids] == [
        ("b1", 30),
        ("b3", 50),
        ("b4", 50),
    ]

    # Increase b1 qty -> loses FIFO priority (moves behind b4)
    a2 = eng.amend_order(symbol="AAPL", order_id="b1", new_qty=40)
    assert a2.reject_reason is None
    assert [(o.order_id, o.visible_qty) for o in eng.get_l3("AAPL").bids] == [
        ("b3", 50),
        ("b4", 50),
        ("b1", 40),
    ]


def test_idempotency_and_invalid_orders() -> None:
    eng = _engine()
    eng.register_symbol("MSFT", tick_size=5, lot_size=10)

    r1 = eng.submit_order(
        OrderRequest(
            "m1", "MSFT", "p1", Side.BUY, OrderType.LIMIT, 20, price=100, idempotency_key="k-1"
        )
    )
    r2 = eng.submit_order(
        OrderRequest(
            "m1", "MSFT", "p1", Side.BUY, OrderType.LIMIT, 20, price=100, idempotency_key="k-1"
        )
    )
    assert not r1.is_duplicate
    assert r2.is_duplicate and r2.events == ()
    assert eng.get_l1("MSFT").best_bid_qty == 20

    # Bad tick/lot
    bad_tick = eng.submit_order(
        OrderRequest("m2", "MSFT", "p1", Side.BUY, OrderType.LIMIT, 20, price=103)
    )
    bad_lot = eng.submit_order(
        OrderRequest("m3", "MSFT", "p1", Side.BUY, OrderType.LIMIT, 15, price=100)
    )
    assert bad_tick.status == OrderStatus.REJECTED.value
    assert bad_lot.status == OrderStatus.REJECTED.value

    with pytest.raises(SymbolNotRegisteredError):
        eng.get_l1("UNKNOWN")


def test_snapshot_and_event_replay_recovery(tmp_path: Path) -> None:
    eng = _engine()
    eng.submit_order(
        OrderRequest(
            "s1", "AAPL", "m1", Side.SELL, OrderType.ICEBERG, 60, price=105, display_qty=20
        )
    )
    eng.submit_order(OrderRequest("s2", "AAPL", "m2", Side.SELL, OrderType.LIMIT, 30, price=105))
    eng.submit_order(OrderRequest("b1", "AAPL", "m3", Side.BUY, OrderType.LIMIT, 50, price=100))

    snap = take_snapshot(eng)
    snap_seq = snap.sequence_number

    # Perform additional mutations after snapshot
    eng.submit_order(OrderRequest("b2", "AAPL", "t1", Side.BUY, OrderType.LIMIT, 25, price=105))
    eng.amend_order(symbol="AAPL", order_id="b1", new_qty=40)
    eng.cancel_order("AAPL", "s2")

    # Persist events to JSONL & read back
    jsonl_path = tmp_path / "events.jsonl"
    write_events_jsonl(eng.event_log, jsonl_path)
    loaded_events = read_events_jsonl(jsonl_path)

    # 1. Recover from snapshot + delta events
    later_events = [e for e in loaded_events if e.sequence_number > snap_seq]
    recovered = recover_from_snapshot_and_events(snap, later_events)

    assert recovered.get_l1("AAPL") == eng.get_l1("AAPL")
    assert recovered.get_l2("AAPL") == eng.get_l2("AAPL")
    assert recovered.get_l3("AAPL") == eng.get_l3("AAPL")

    # 2. Full replay from scratch
    replayed = replay_events([("AAPL", 1, 1)], loaded_events)
    assert replayed.get_l2("AAPL") == eng.get_l2("AAPL")
    assert replayed.get_l3("AAPL") == eng.get_l3("AAPL")


def test_concurrent_order_submissions_preserve_invariants() -> None:
    c_eng = ConcurrentMatchingEngine()
    c_eng.register_symbol("AAPL", tick_size=1, lot_size=1)

    def worker(wid: int) -> None:
        for i in range(50):
            side = Side.BUY if (i + wid) % 2 == 0 else Side.SELL
            price = 100 + ((i % 5) - 2)
            c_eng.submit_order(
                OrderRequest(
                    order_id=f"w{wid}-{i}",
                    symbol="AAPL",
                    participant_id=f"p{wid}",
                    side=side,
                    order_type=OrderType.LIMIT,
                    qty=10,
                    price=price,
                )
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(worker, range(4)))

    l1 = c_eng.get_l1("AAPL")
    if l1.best_bid_price is not None and l1.best_ask_price is not None:
        assert l1.best_bid_price < l1.best_ask_price
    for oid, order in c_eng.engine._all_orders.items():
        assert (
            order.filled_qty + order.cancelled_qty + order.remaining_qty == order.original_qty
        ), oid


def test_sell_stops_cancel_expire_and_json_snapshot() -> None:
    from engine.snapshot import EngineSnapshot

    eng = _engine()
    eng.submit_order(OrderRequest("b1", "AAPL", "m1", Side.BUY, OrderType.LIMIT, 50, price=95))
    eng.submit_order(OrderRequest("b2", "AAPL", "m1", Side.BUY, OrderType.LIMIT, 50, price=90))
    eng.submit_order(OrderRequest("s_init", "AAPL", "m2", Side.SELL, OrderType.LIMIT, 10, price=95))

    # Sell STOP at 95, Sell STOP at 92 (cancelled), Sell STOP_LIMIT DAY at 88 (expired)
    eng.submit_order(
        OrderRequest(
            "ss1", "AAPL", "t1", Side.SELL, OrderType.STOP, 40, stop_price=95, tif=TimeInForce.IOC
        )
    )
    eng.submit_order(
        OrderRequest(
            "ss_cancel",
            "AAPL",
            "t1",
            Side.SELL,
            OrderType.STOP,
            20,
            stop_price=92,
            tif=TimeInForce.IOC,
        )
    )
    eng.submit_order(
        OrderRequest(
            "ss_day",
            "AAPL",
            "t1",
            Side.SELL,
            OrderType.STOP_LIMIT,
            10,
            price=88,
            stop_price=88,
            tif=TimeInForce.DAY,
        )
    )

    assert eng.cancel_order("AAPL", "ss_cancel").status == OrderStatus.CANCELLED.value
    snap_json = take_snapshot(eng).to_json()
    restored = recover_from_snapshot_and_events(EngineSnapshot.from_json(snap_json), [])
    assert restored.get_l1("AAPL") == eng.get_l1("AAPL")

    # Trigger sell stop by matching b1 at 95
    eng.submit_order(
        OrderRequest("sell_trig", "AAPL", "t2", Side.SELL, OrderType.LIMIT, 10, price=95)
    )
    ss1 = eng.get_order("ss1")
    assert ss1 is not None and ss1.filled_qty == 40

    # Expire remaining DAY stop order
    exp = eng.expire_day_orders("AAPL")
    assert any(e.event_type is EventType.ORDER_EXPIRED for e in exp)
    ss_day = eng.get_order("ss_day")
    assert ss_day is not None and ss_day.status is OrderStatus.EXPIRED

    # Replay entire event log including stop trigger & expiry
    replayed = replay_events([("AAPL", 1, 1)], eng.event_log)
    assert replayed.get_l2("AAPL") == eng.get_l2("AAPL")


def test_amend_edge_cases_and_concurrent_wrapper() -> None:
    c_eng = ConcurrentMatchingEngine(_engine(amend=AmendPolicy.ALWAYS_LOSE_PRIORITY))
    c_eng.register_symbol("AAPL", tick_size=1, lot_size=1)
    c_eng.submit_order(OrderRequest("b1", "AAPL", "p1", Side.BUY, OrderType.LIMIT, 30, price=100))
    c_eng.submit_order(OrderRequest("b2", "AAPL", "p2", Side.BUY, OrderType.LIMIT, 30, price=100))
    c_eng.submit_order(
        OrderRequest("s1", "AAPL", "p3", Side.SELL, OrderType.POST_ONLY, 20, price=105)
    )

    # ALWAYS_LOSE_PRIORITY moves b1 behind b2 even on qty decrease
    c_eng.amend_order(symbol="AAPL", order_id="b1", new_qty=20)
    assert [o.order_id for o in c_eng.get_l3("AAPL").bids] == ["b2", "b1"]

    # POST_ONLY amend that would cross is rejected cleanly, keeping s1 resting
    bad_po = c_eng.amend_order(symbol="AAPL", order_id="s1", new_price=100)
    assert bad_po.reject_reason is not None
    assert c_eng.get_l2("AAPL").asks[0].price == 105

    # Invalid amends & cancel
    assert (
        c_eng.amend_order(symbol="AAPL", order_id="missing", new_qty=10).reject_reason is not None
    )
    assert c_eng.amend_order(symbol="AAPL", order_id="b1").reject_reason is not None
    assert c_eng.amend_order(symbol="AAPL", order_id="b1", new_price=-5).reject_reason is not None
    assert c_eng.amend_order(symbol="AAPL", order_id="b1", new_qty=0).reject_reason is not None
    assert c_eng.cancel_order("AAPL", "b1", participant_id="wrong").reject_reason is not None
    assert (
        c_eng.cancel_order("AAPL", "b1", participant_id="p1").status == OrderStatus.CANCELLED.value
    )
