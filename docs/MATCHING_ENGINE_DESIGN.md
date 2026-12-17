# TRADEX PRO — Matching Engine & Event System Design

> **Phase:** 1 (Implemented & Verified — awaiting Phase 1 approval)
> **Scope:** Core (Phase 1 deliverable)

---

## 1. Design Principles & Isolation

1. **Zero External Dependencies:** `engine/` depends solely on the Python 3.12 standard library. It has **no** imports from `api/`, `storage/`, `accounts/`, `risk/`, `market_data/`, or `frontend/`.
2. **Integer Arithmetic Only:** Prices and quantities inside the matching engine are strictly positive integers (`price_ticks: int`, `qty_lots: int`), converted at the boundary using instrument `tick_size` and `lot_size`. Floating-point numbers never enter the order book.
3. **Single-Writer Sequential Determinism:** Each symbol book processes commands sequentially under a deterministic monotonic `sequence_number`. Given the same initial snapshot + ordered command stream, execution is 100% deterministic.

---

## 2. Order Book Data Structures & Complexity Analysis

Each `OrderBook(symbol)` maintains:
- **Order Index (`_orders: dict[str, OrderNode]`):** Maps `order_id -> OrderNode` for O(1) lookup on cancel/amend.
- **Price Levels (`_bid_levels: dict[int, PriceLevel]`, `_ask_levels: dict[int, PriceLevel]`):** Maps `price_ticks -> PriceLevel`.
- **Sorted Price Keys (`_bid_prices: list[int]`, `_ask_prices: list[int]`):**
  - `_ask_prices` maintained ascending; best ask is `_ask_prices[0]` (or min-heap / `bisect` sorted list — see trade-off below).
  - `_bid_prices` maintained ascending so best bid is `_bid_prices[-1]` (making `pop()` O(1) when best bid empties!).
  - *Implementation note:* In Python, for realistic active price-level counts per symbol (typically 50–2,000 active levels), a `bisect`-maintained sorted `list[int]` (or lazy min/max-heap paired with active-level dict) gives O(1) best-price read and very low constant overhead. We will benchmark `bisect` sorted price list vs. lazy-heap in Phase 1 and keep the cleanest fast structure behind `OrderBook`.
- **FIFO Queue per `PriceLevel`:** A custom intrusive doubly linked list (`head`, `tail`, `total_visible_qty`, `order_count`) where each `OrderNode` holds `prev` and `next` pointers.
  - Why intrusive doubly linked list over `collections.deque`? Removing an arbitrary cancelled order from the middle of a level is **O(1)** without linear scans or tombstones bloating queue iteration during matching.
- **Stop Book (`_stop_bids`, `_stop_asks`):** Untriggered `STOP` and `STOP_LIMIT` orders indexed by `stop_price` (triggered when `last_trade_price >= stop_price` for buy stops, `<= stop_price` for sell stops).
- **Idempotency Cache (`_seen_idempotency: dict[str, str]`):** Maps `idempotency_key -> order_id` (bounded/persisted in snapshots) so duplicate requests return the original acceptance/state without creating duplicate orders or trades.

### Algorithmic Complexity Table

Let $P$ be the number of active price levels on one side of the book, $Q$ the number of orders at a single price level, and $M$ the number of resting orders matched by an incoming aggressive order.

| Operation | Complexity | Mechanism |
| :--- | :--- | :--- |
| **Best Bid / Best Ask lookup** | **$O(1)$** | Read `_bid_prices[-1]` / `_ask_prices[0]` (or heap top after skipping empty levels). |
| **Order Lookup by ID** | **$O(1)$** | Hash lookup in `_orders[order_id]`. |
| **Cancel Order** | **$O(1)$** queue unlink + **$O(\log P)$** or **$O(P)$** only if level becomes empty | Unlink `OrderNode` in O(1) via `prev`/`next`; remove empty `PriceLevel` from sorted price list (`O(log P)` binary search; `O(1)` if best bid via `pop()`). |
| **Insert Resting Order (existing price)** | **$O(1)$** | Hash lookup of `PriceLevel` + append to doubly linked list tail. |
| **Insert Resting Order (new price level)** | **$O(\log P)$** search (+ $O(P)$ list shift, tiny in C for $P < 2000$) or **$O(\log P)$** with lazy heap | Insert `price_ticks` into sorted price index + create `PriceLevel`. |
| **Match Incoming Order** | **$O(M + L_{\text{cleared}})$** | Iterate best opposite level FIFO head; unlink filled orders in O(1); pop cleared price levels. |
| **Amend Order (size decrease only)** | **$O(1)$** | Mutate `remaining_qty` in place while preserving FIFO time priority. |
| **Amend Order (price change or size increase)** | **$O(\text{Cancel} + \text{Insert})$** | Cancel from old position and re-insert at tail of target price level (loses time priority per exchange rules). |

---

## 3. Order Types, Time-in-Force, Amend & Self-Trade Prevention

### 3.1 Supported Order Types
| Type | Behaviour |
| :--- | :--- |
| **MARKET** | Sweeps opposite book immediately regardless of price up to available liquidity; unfilled remainder is cancelled/expired (never rests). |
| **LIMIT** | Executes against opposite orders at price equal to or better than `limit_price`; unfilled remainder rests (subject to TIF). |
| **STOP** | Rests in stop book until `last_trade_price` reaches `stop_price` (buy: `>= stop_price`, sell: `<= stop_price`), then converts into a `MARKET` order. |
| **STOP_LIMIT** | Rests in stop book until triggered, then enters as a `LIMIT` order at `limit_price`. |
| **ICEBERG** | Limit order specifying `display_qty` (`<= total_qty`) and hidden reserve `hidden_qty`. Only `display_qty` is shown in L2/L3 public book updates. When `display_qty` fills completely and `hidden_qty > 0`, a new slice of `min(display_qty, hidden_qty)` is replenished at the **back** of the same price level's FIFO queue (loses time priority on replenishment). |
| **POST_ONLY** | Limit order that must add liquidity only. If any portion would immediately cross/match the opposite book, the entire order is rejected (`OrderRejected`) rather than taking liquidity. |

### 3.2 Time-in-Force (TIF)
- **GTC (Good-Till-Cancelled):** Remains active until filled or explicitly cancelled.
- **IOC (Immediate-or-Cancel):** Matches as much as possible immediately; any unfilled remainder is immediately cancelled (`CANCELLED` if partial fill, `EXPIRED`/`CANCELLED` per status rules — we will standardize unfilled IOC remainder cancellation with `CancelReason.IOC_UNFILLED`).
- **FOK (Fill-or-Kill):** Pre-checks total available opposite liquidity at or better than limit price (accounting for STP if applicable); executes in full immediately or rejects/cancels entirely with zero partial fills.
- **DAY:** Active for the current trading session; automatically expired (`EXPIRED`) at session close.

### 3.3 Amend Priority Rules
Configurable per exchange/engine config (`AmendPolicy`):
- **Default (`STANDARD_FIFO`):**
  - Decreasing `qty` (where `new_qty > filled_qty`): **retains** FIFO queue priority.
  - Increasing `qty` or changing `price`: **loses** FIFO priority (re-queued at tail with new `sequence_number`).
  - Reducing `new_qty <= filled_qty`: rejected as invalid amend (use cancel instead).

### 3.4 Self-Trade Prevention (STP)
Every order carries `participant_id` (and optional `stp_policy`, defaulting to exchange config):
- `CANCEL_NEWEST`: Cancel the incoming aggressive order (stop matching), leave resting order intact.
- `CANCEL_OLDEST`: Cancel the resting opposite order, continue matching incoming order against next FIFO order.
- `CANCEL_BOTH`: Cancel both the resting order and the incoming order.
- `DECREMENT_AND_CANCEL`: Subtract `min(incoming_rem, resting_rem)` from both; whichever hits 0 is cancelled (both if equal).

---

## 4. Order State Machine

Every order follows a strict finite state machine. Any illegal transition raises `InvalidOrderTransitionError`.

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> VALIDATED: validate()
    CREATED --> REJECTED: validation_failed
    VALIDATED --> OPEN: accepted_to_book_or_stop
    VALIDATED --> REJECTED: post_only_would_cross / fok_unfilled
    VALIDATED --> PARTIALLY_FILLED: immediate_partial_fill
    VALIDATED --> FILLED: immediate_full_fill
    VALIDATED --> CANCELLED: ioc_no_fill / stp_cancel
    OPEN --> PARTIALLY_FILLED: partial_fill
    OPEN --> FILLED: full_fill
    OPEN --> CANCELLED: cancel / stp_cancel / ioc_unfilled
    OPEN --> EXPIRED: day_session_close
    PARTIALLY_FILLED --> PARTIALLY_FILLED: partial_fill
    PARTIALLY_FILLED --> FILLED: final_fill
    PARTIALLY_FILLED --> CANCELLED: cancel_remainder / ioc_remainder
    PARTIALLY_FILLED --> EXPIRED: day_session_close
```

---

## 5. Event Sourcing, Market Data Views & Snapshots

### 5.1 Engine Events
Each event has `event_id`, `sequence_number`, `timestamp_ns`, `symbol`, `event_type`, `related_order_ids`, and `payload`:
- `OrderAccepted`, `OrderRejected`, `OrderAmended`, `OrderCancelled`, `OrderExpired`, `StopTriggered`
- `Fill` (per-order execution slice: `order_id`, `trade_id`, `fill_price`, `fill_qty`, `leaves_qty`, `liquidity_role: MAKER | TAKER`)
- `Trade` (matched pair summary: `trade_id`, `maker_order_id`, `taker_order_id`, `buyer_id`, `seller_id`, `price`, `qty`)
- `BookUpdate` (delta or snapshot summary for L1/L2/L3 subscribers)

### 5.2 L1 / L2 / L3 Data Views
- **L1 (Top of Book):** Best bid price/size, best ask price/size, last trade price/size, timestamp, sequence number.
- **L2 (Aggregated Price Depth):** Top $N$ bid and ask levels aggregated by visible quantity per price level (`hidden_qty` of Icebergs excluded).
- **L3 (Order-by-Order Depth):** Individual visible resting orders in FIFO queue order per price level (order ID, price, visible qty, sequence).

---

## 6. Implemented Modules, Verification & Measured Benchmarks (Phase 1)

### 6.1 Implemented Files (`engine/`)
- `engine/types.py`: `Side`, `OrderType`, `TimeInForce`, `OrderStatus`, `VALID_TRANSITIONS`, `STPPolicy`, `AmendPolicy`, `LiquidityRole`, domain exceptions.
- `engine/events.py`: `EngineEvent`, `EventType`, `L1Quote`, `L2BookView`, `L3BookView`, `CommandResult`, `DeterministicClock`, `EventFactory`.
- `engine/order.py`: `Order` (strict FSM + integer tick/qty conservation + Iceberg replenishment) and `OrderNode` (intrusive doubly linked list node with `__slots__`).
- `engine/book.py`: `PriceLevel` (O(1) FIFO append/unlink), `StopBook`, and `OrderBook` (`_bid_prices` ascending and `_neg_ask_prices` ascending so best-level removal is O(1) `.pop()` on both sides).
- `engine/matching.py`: `MatchingEngine`, `OrderRequest`, `ConcurrentMatchingEngine` (RLock-synchronized wrapper), idempotency cache, all 6 order types, 4 TIFs, amend priority rules, and all 4 STP policies.
- `engine/snapshot.py`: `EngineSnapshot`, `take_snapshot`, `restore_from_snapshot`, `apply_event`, `recover_from_snapshot_and_events`, `replay_events`, JSONL persistence (`write_events_jsonl` / `read_events_jsonl`).

### 6.2 Measured Verification Results (2026-12-17)
- **Ruff (`ruff check engine tests benchmarks scripts`):** Passed (`All checks passed!`)
- **Mypy (`mypy engine tests` strict):** Passed (`Success: no issues found in 10 source files`)
- **Test Suite (`pytest tests --cov=engine --cov-report=term-missing -v`):** **28 passed in 2.00s** (unit, FSM, concurrency, JSONL/snapshot recovery, and Hypothesis property-based invariant tests).
- **Statement + Branch Coverage on `engine/`:** **91% total** (`engine/__init__.py`: 100%, `engine/events.py`: 97%, `engine/order.py`: 97%, `engine/types.py`: 98%, `engine/snapshot.py`: 94%, `engine/matching.py`: 91%, `engine/book.py`: 86%).

### 6.3 Measured Benchmarks
**Hardware & Runtime:** Windows 11 (`Windows-11-10.0.26300-SP0`), 12 logical CPUs (`os.cpu_count() == 12`), Python `3.12.4`.
**Workload:** 80% Limit GTC (`price = 1000 + randint(-5, 5)`, `qty = 5..50`), 20% Market IOC (`qty = 1..20`), 16 participants, `_record_events = False`.

1. **`pytest-benchmark` (`pytest benchmarks/bench_matching_engine.py`):**
   - **10,000 orders (3 rounds):** `mean = 171.1445 ms`, `min = 169.5571 ms`, `median = 170.8203 ms` (~58,430 orders/sec)
   - **100,000 orders (1 round):** `mean = 1,771.5114 ms` (~56,449 orders/sec)

2. **Latency Percentiles & Memory (`python -m scripts.run_phase1_benchmarks`):**

| Scale | Elapsed | Throughput | Mean Latency | P50 | P95 | P99 | Memory |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **10,000 orders** | 0.163 s | 61,420.5 orders/sec | 16.13 us | 14.30 us | 33.10 us | 44.90 us | 3.37 MB (`tracemalloc` peak) |
| **100,000 orders** | 1.844 s | 54,242.8 orders/sec | 18.26 us | 17.10 us | 37.20 us | 47.90 us | 35.27 MB (`tracemalloc` peak) |
| **1,000,000 orders** | 26.824 s | 37,279.9 orders/sec | 26.58 us | 23.60 us | 51.80 us | 67.20 us | 703.02 MB (Windows Peak Working Set RSS incl. prebuilt workload) |

### 6.4 Observations & Known Limitations
- **Pure Python vs. 100k+ Aspirational Target:** Measured single-threaded pure Python throughput is **37.3k–61.4k orders/sec** depending on scale; it does **not** reach 100k+ orders/sec in pure CPython without pruning terminal orders from `_all_orders` and/or compiling hot paths (Cython/Numba/C++/Rust port).
- **Terminal Order Retention:** `_all_orders` currently retains terminal orders in RAM for fast `get_order()` lookups; at 1M+ orders, archiving terminal orders to storage (Phase 4) will keep steady-state memory flat.
- **Stop Amendments:** Amending an untriggered `STOP` or `STOP_LIMIT` order is explicitly rejected in Phase 1 (users cancel and resubmit).
