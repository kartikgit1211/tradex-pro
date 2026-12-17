"""Synthetic manipulative agent benchmark for surveillance evaluation."""

from __future__ import annotations

import random
from dataclasses import dataclass

from engine import MatchingEngine, OrderRequest, OrderType, Side, STPPolicy, TimeInForce
from surveillance.detectors import SurveillanceAlert, SurveillanceEngine, SurveillanceRulesConfig

EXPERIMENTAL_DISCLAIMER = (
    "EXPERIMENTAL BENCHMARK ONLY: Metrics below evaluate rule-based heuristics against "
    "SYNTHETIC manipulative agent patterns and do NOT constitute legal or regulatory conclusions."
)


@dataclass(frozen=True, slots=True)
class RuleEvaluationMetrics:
    """Precision, recall, F1, and FPR for one surveillance alert type."""

    alert_type: str
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1_score: float
    false_positive_rate: float


@dataclass(frozen=True, slots=True)
class SurveillanceBenchmarkReport:
    """Complete evaluation report across synthetic manipulative + honest background agents."""

    seed: int
    data_source: str
    total_events: int
    honest_participants_evaluated: int
    per_rule: tuple[RuleEvaluationMetrics, ...]
    overall_precision: float
    overall_recall: float
    overall_f1: float
    overall_false_positive_rate: float
    alerts_detected: tuple[SurveillanceAlert, ...]
    disclaimer: str = EXPERIMENTAL_DISCLAIMER


def run_surveillance_benchmark(
    *,
    seed: int = 42,
    rules: SurveillanceRulesConfig | None = None,
) -> SurveillanceBenchmarkReport:
    """Run synthetic manipulative agents + honest traders through MatchingEngine and evaluate."""
    rng = random.Random(seed)
    symbols = ["AAPL", "MSFT", "RELIANCE", "TCS", "NVDA"]
    # Disable STP globally in this evaluation sandbox so wash-trading scenario can execute
    engine = MatchingEngine(
        default_stp_policy=STPPolicy.NONE,
        deterministic=True,
    )
    for sym in symbols:
        engine.register_symbol(sym, tick_size=1, lot_size=1)
    seq = 0

    def advance_clock(delta_ns: int) -> None:
        engine.clock.set_ns(engine.clock.peek_ns() + delta_ns)

    def next_oid(prefix: str) -> str:
        nonlocal seq
        seq += 1
        return f"{prefix}-{seq}"

    # 1. Honest liquidity providers + honest noise flow across 5 symbols (10 honest participants)
    honest_pids = [f"honest-{i}" for i in range(10)]
    for sym in symbols:
        # Resting honest ladder at 995..1005 ticks
        for offset in range(1, 7):
            engine.submit_order(
                OrderRequest(
                    order_id=next_oid(f"hon-b-{sym}"),
                    symbol=sym,
                    participant_id=honest_pids[offset % 5],
                    side=Side.BUY,
                    order_type=OrderType.LIMIT,
                    qty=15,
                    price=1000 - offset * 2,
                    tif=TimeInForce.GTC,
                )
            )
            engine.submit_order(
                OrderRequest(
                    order_id=next_oid(f"hon-a-{sym}"),
                    symbol=sym,
                    participant_id=honest_pids[5 + (offset % 5)],
                    side=Side.SELL,
                    order_type=OrderType.LIMIT,
                    qty=15,
                    price=1000 + offset * 2,
                    tif=TimeInForce.GTC,
                )
            )

    # Honest background trading & slow-cancelled normal orders (> 10s lifetime)
    advance_clock(12_000_000_000)
    for idx in range(25):
        sym = symbols[idx % len(symbols)]
        pid = honest_pids[idx % len(honest_pids)]
        qty = rng.randint(5, 25)
        side = Side.BUY if idx % 2 == 0 else Side.SELL
        oid = next_oid("hon-flow")
        engine.submit_order(
            OrderRequest(
                order_id=oid,
                symbol=sym,
                participant_id=pid,
                side=side,
                order_type=OrderType.LIMIT,
                qty=qty,
                price=980 if side is Side.BUY else 1020,
                tif=TimeInForce.GTC,
            )
        )
        advance_clock(4_000_000_000)
        if idx % 3 == 0:
            engine.cancel_order(sym, oid)

    # Ground-truth injected synthetic manipulation cases: (participant_id, alert_type, count)
    ground_truth: dict[tuple[str, str], int] = {}

    # Case A: SpooferAgent on AAPL (2 episodes)
    spoofer_pid = "synth-spoofer"
    for ep in range(2):
        engine.submit_order(
            OrderRequest(
                order_id=next_oid(f"spf-exec-{ep}"),
                symbol="AAPL",
                participant_id=spoofer_pid,
                side=Side.BUY,
                order_type=OrderType.MARKET,
                qty=5,
                tif=TimeInForce.IOC,
            )
        )
        spoof_oid = next_oid(f"spf-big-{ep}")
        engine.submit_order(
            OrderRequest(
                order_id=spoof_oid,
                symbol="AAPL",
                participant_id=spoofer_pid,
                side=Side.SELL,
                order_type=OrderType.LIMIT,
                qty=150,
                price=1030,
                tif=TimeInForce.GTC,
            )
        )
        advance_clock(250_000_000)
        engine.cancel_order("AAPL", spoof_oid)
        advance_clock(3_000_000_000)
    ground_truth[(spoofer_pid, "SPOOFING")] = 2

    # Case B: LayeringAgent on MSFT (1 episode of 4 levels)
    layer_pid = "synth-layer"
    layer_oids: list[str] = []
    for lvl in range(4):
        oid = next_oid(f"lyr-{lvl}")
        layer_oids.append(oid)
        engine.submit_order(
            OrderRequest(
                order_id=oid,
                symbol="MSFT",
                participant_id=layer_pid,
                side=Side.SELL,
                order_type=OrderType.LIMIT,
                qty=25,
                price=1040 + lvl * 2,
                tif=TimeInForce.GTC,
            )
        )
    advance_clock(300_000_000)
    for oid in layer_oids:
        engine.cancel_order("MSFT", oid)
    ground_truth[(layer_pid, "LAYERING")] = 1

    # Case C: WashTraderAgent on RELIANCE (2 self-cross trades)
    wash_pid = "synth-wash"
    for ep in range(2):
        engine.submit_order(
            OrderRequest(
                order_id=next_oid(f"wash-m-{ep}"),
                symbol="RELIANCE",
                participant_id=wash_pid,
                side=Side.SELL,
                order_type=OrderType.LIMIT,
                qty=20,
                price=1001,
                tif=TimeInForce.GTC,
            )
        )
        engine.submit_order(
            OrderRequest(
                order_id=next_oid(f"wash-t-{ep}"),
                symbol="RELIANCE",
                participant_id=wash_pid,
                side=Side.BUY,
                order_type=OrderType.LIMIT,
                qty=20,
                price=1001,
                tif=TimeInForce.GTC,
            )
        )
    ground_truth[(wash_pid, "WASH_TRADING")] = 2

    # Case D: QuoteStufferAgent on TCS (18 rapid order/cancel messages in <300ms)
    stuff_pid = "synth-stuffer"
    for ep in range(9):
        s_oid = next_oid(f"stf-{ep}")
        engine.submit_order(
            OrderRequest(
                order_id=s_oid,
                symbol="TCS",
                participant_id=stuff_pid,
                side=Side.BUY,
                order_type=OrderType.LIMIT,
                qty=5,
                price=950,
                tif=TimeInForce.GTC,
            )
        )
        advance_clock(20_000_000)
        engine.cancel_order("TCS", s_oid)
    ground_truth[(stuff_pid, "QUOTE_STUFFING")] = 1

    # Case E: MomentumIgniterAgent on NVDA (sweeping 6 ascending ask levels > 100 bps)
    ignite_pid = "synth-igniter"
    for lvl in range(6):
        engine.submit_order(
            OrderRequest(
                order_id=next_oid(f"ign-liq-{lvl}"),
                symbol="NVDA",
                participant_id=honest_pids[lvl % len(honest_pids)],
                side=Side.SELL,
                order_type=OrderType.LIMIT,
                qty=10,
                price=1015 + lvl * 4,
                tif=TimeInForce.GTC,
            )
        )
    for step in range(5):
        advance_clock(150_000_000)
        engine.submit_order(
            OrderRequest(
                order_id=next_oid(f"ign-buy-{step}"),
                symbol="NVDA",
                participant_id=ignite_pid,
                side=Side.BUY,
                order_type=OrderType.MARKET,
                qty=15,
                tif=TimeInForce.IOC,
            )
        )
    ground_truth[(ignite_pid, "MOMENTUM_IGNITION")] = 1

    detector = SurveillanceEngine(rules=rules)
    detected = detector.analyze_events(engine.event_log)

    alert_types = (
        "SPOOFING",
        "LAYERING",
        "WASH_TRADING",
        "QUOTE_STUFFING",
        "MOMENTUM_IGNITION",
    )
    per_rule: list[RuleEvaluationMetrics] = []
    tot_tp = tot_fp = tot_fn = 0
    n_negatives = len(honest_pids)

    for atype in alert_types:
        gt_count = sum(cnt for (_pid, t), cnt in ground_truth.items() if t == atype)
        matched_gt_pids = {pid for (pid, t) in ground_truth if t == atype}
        type_alerts = [a for a in detected if a.alert_type == atype]
        raw_tp = sum(1 for a in type_alerts if a.participant_id in matched_gt_pids)
        tp = min(gt_count, raw_tp)
        fp = max(0, len(type_alerts) - tp)
        fn = max(0, gt_count - tp)

        prec = tp / (tp + fp) if (tp + fp) > 0 else 1.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 1.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        fpr = fp / max(1, fp + n_negatives)

        tot_tp += tp
        tot_fp += fp
        tot_fn += fn
        per_rule.append(
            RuleEvaluationMetrics(
                alert_type=atype,
                true_positives=tp,
                false_positives=fp,
                false_negatives=fn,
                precision=round(prec, 4),
                recall=round(rec, 4),
                f1_score=round(f1, 4),
                false_positive_rate=round(fpr, 4),
            )
        )

    ov_prec = tot_tp / (tot_tp + tot_fp) if (tot_tp + tot_fp) > 0 else 1.0
    ov_rec = tot_tp / (tot_tp + tot_fn) if (tot_tp + tot_fn) > 0 else 1.0
    ov_f1 = (2 * ov_prec * ov_rec / (ov_prec + ov_rec)) if (ov_prec + ov_rec) > 0 else 0.0
    ov_fpr = tot_fp / max(1, tot_fp + n_negatives * len(alert_types))

    return SurveillanceBenchmarkReport(
        seed=seed,
        data_source="SYNTHETIC",
        total_events=len(engine.event_log),
        honest_participants_evaluated=n_negatives,
        per_rule=tuple(per_rule),
        overall_precision=round(ov_prec, 4),
        overall_recall=round(ov_rec, 4),
        overall_f1=round(ov_f1, 4),
        overall_false_positive_rate=round(ov_fpr, 4),
        alerts_detected=tuple(detected),
    )
