"""Portfolio risk analytics: historical volatility, drawdown, concentration, and exposure."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from accounts.account import Account
from accounts.types import ZERO, quantize_money, to_decimal
from risk.limits import RiskEngine, RiskEvent, RiskSeverity


@dataclass(frozen=True, slots=True)
class PortfolioRiskMetrics:
    """Aggregated portfolio risk measurements."""

    account_id: str
    equity: Decimal
    gross_exposure: Decimal
    net_exposure: Decimal
    leverage: Decimal
    max_single_symbol_weight: Decimal
    concentration_hhi: Decimal
    current_drawdown_pct: Decimal
    max_drawdown_pct: Decimal
    annualized_volatility_pct: Decimal


def compute_historical_volatility(
    equity_or_price_series: list[Decimal] | tuple[Decimal, ...],
    *,
    periods_per_year: int = 252,
) -> Decimal:
    """Compute annualized sample volatility (in percent, e.g., 18.50 = 18.50%) from series."""
    if len(equity_or_price_series) < 3:
        return ZERO
    vals = [float(to_decimal(v)) for v in equity_or_price_series]
    returns: list[float] = []
    for i in range(1, len(vals)):
        if vals[i - 1] > 0.0 and vals[i] > 0.0:
            returns.append(math.log(vals[i] / vals[i - 1]))
    if len(returns) < 2:
        return ZERO
    mean_r = sum(returns) / len(returns)
    var = sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)
    ann_vol_pct = math.sqrt(var) * math.sqrt(periods_per_year) * 100.0
    return Decimal(f"{ann_vol_pct:.6f}").quantize(Decimal("0.0001"))


def compute_drawdowns(
    equity_curve: list[Decimal] | tuple[Decimal, ...],
) -> tuple[Decimal, Decimal]:
    """Return (current_drawdown_pct, max_drawdown_pct) as non-negative percentages."""
    if not equity_curve:
        return ZERO, ZERO
    peak = to_decimal(equity_curve[0])
    max_dd = ZERO
    curr_dd = ZERO
    for raw in equity_curve:
        val = to_decimal(raw)
        if val > peak:
            peak = val
        if peak > ZERO:
            dd = (peak - val) / peak * Decimal("100")
            if dd > max_dd:
                max_dd = dd
            curr_dd = dd
    return quantize_money(curr_dd), quantize_money(max_dd)


def compute_concentration(
    account: Account,
    mark_prices: dict[str, Decimal],
) -> tuple[Decimal, Decimal]:
    """Return (max_single_symbol_weight, herfindahl_hirschman_index) in [0, 1]."""
    gross = account.gross_market_value(mark_prices)
    if gross <= ZERO:
        return ZERO, ZERO
    max_w = ZERO
    hhi = ZERO
    for sym, pos in account.positions.items():
        if pos.qty == ZERO:
            continue
        mp = to_decimal(mark_prices.get(sym, pos.avg_cost))
        w = (abs(pos.qty) * mp) / gross
        if w > max_w:
            max_w = w
        hhi += w * w
    return quantize_money(max_w), quantize_money(hhi)


def compute_portfolio_risk_metrics(
    *,
    account: Account,
    mark_prices: dict[str, Decimal],
    equity_history: list[Decimal] | tuple[Decimal, ...] = (),
    periods_per_year: int = 252,
) -> PortfolioRiskMetrics:
    """Compute comprehensive risk analytics for an account."""
    eq = account.equity(mark_prices)
    gross = account.gross_market_value(mark_prices)
    net = account.net_market_value(mark_prices)
    leverage = quantize_money(gross / eq) if eq > ZERO else ZERO
    max_w, hhi = compute_concentration(account, mark_prices)
    curr_dd, max_dd = compute_drawdowns(equity_history)
    ann_vol = compute_historical_volatility(equity_history, periods_per_year=periods_per_year)
    return PortfolioRiskMetrics(
        account_id=account.account_id,
        equity=eq,
        gross_exposure=gross,
        net_exposure=net,
        leverage=leverage,
        max_single_symbol_weight=max_w,
        concentration_hhi=hhi,
        current_drawdown_pct=curr_dd,
        max_drawdown_pct=max_dd,
        annualized_volatility_pct=ann_vol,
    )


def check_limit_breach_alerts(
    *,
    metrics: PortfolioRiskMetrics,
    risk_engine: RiskEngine,
    participant_id: str,
    max_drawdown_alert_pct: Decimal = Decimal("10"),
    max_concentration_alert: Decimal = Decimal("0.50"),
    timestamp_ns: int = 0,
) -> tuple[RiskEvent, ...]:
    """Emit RiskEvents when drawdown, exposure, or concentration limits are breached."""
    alerts: list[RiskEvent] = []
    limits = risk_engine.get_limits(metrics.account_id)

    if metrics.gross_exposure > limits.max_gross_exposure:
        alerts.append(
            risk_engine.record_event(
                account_id=metrics.account_id,
                participant_id=participant_id,
                symbol=None,
                rule_name="GROSS_EXPOSURE_BREACH",
                severity=RiskSeverity.CRITICAL,
                action_taken="ALERT_RAISED",
                message=(
                    f"Gross exposure {metrics.gross_exposure} exceeds "
                    f"{limits.max_gross_exposure}"
                ),
                timestamp_ns=timestamp_ns,
            )
        )
    if metrics.current_drawdown_pct > to_decimal(max_drawdown_alert_pct):
        alerts.append(
            risk_engine.record_event(
                account_id=metrics.account_id,
                participant_id=participant_id,
                symbol=None,
                rule_name="DRAWDOWN_LIMIT_BREACH",
                severity=RiskSeverity.WARNING,
                action_taken="ALERT_RAISED",
                message=(
                    f"Drawdown {metrics.current_drawdown_pct}% exceeds "
                    f"{max_drawdown_alert_pct}%"
                ),
                timestamp_ns=timestamp_ns,
            )
        )
    if metrics.max_single_symbol_weight > to_decimal(max_concentration_alert):
        alerts.append(
            risk_engine.record_event(
                account_id=metrics.account_id,
                participant_id=participant_id,
                symbol=None,
                rule_name="CONCENTRATION_LIMIT_BREACH",
                severity=RiskSeverity.INFO,
                action_taken="ALERT_RAISED",
                message=(
                    f"Single-symbol concentration {metrics.max_single_symbol_weight} "
                    f"exceeds {max_concentration_alert}"
                ),
                timestamp_ns=timestamp_ns,
            )
        )
    return tuple(alerts)
