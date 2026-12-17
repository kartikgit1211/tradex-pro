"""Time-aware ML direction models with zero random splits, uncertainty & honest OOS metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from market_data.bars import BarData

FEATURE_NAMES: tuple[str, ...] = (
    "ret_1",
    "ret_5",
    "vol_10",
    "ma_ratio_5_20",
    "rsi_14",
    "spread_bps",
    "vol_ratio_10",
)

SUPPORTED_MODELS = frozenset({"logistic_regression", "random_forest", "gradient_boosting"})

ML_EDUCATIONAL_DISCLAIMER = (
    "EDUCATIONAL & RESEARCH USE ONLY: Evaluated strictly chronologically with zero random "
    "splits and a 1-bar purge gap. Financial time series exhibit regime shifts and low SNR; "
    "outputs are probabilistic indicators with explicit uncertainty and NOT trading advice."
)


@dataclass(frozen=True, slots=True)
class TimeAwareMLResult:
    """Honest out-of-sample evaluation, feature importance, and uncertainty estimate."""

    symbol: str
    model_name: str
    data_source: str
    split_method: str
    n_train: int
    n_test: int
    accuracy: float
    balanced_accuracy: float
    baseline_majority_accuracy: float
    precision: float
    recall: float
    f1_score: float
    roc_auc: float | None
    brier_score: float
    cv_accuracy_mean: float
    cv_accuracy_std: float
    feature_importance: dict[str, float]
    latest_prob_up: float
    latest_prediction: str
    latest_entropy_uncertainty: float
    latest_confidence: float
    mean_test_entropy: float
    disclaimer: str = ML_EDUCATIONAL_DISCLAIMER


def build_causal_feature_matrix(
    bars: list[BarData],
) -> tuple[
    np.ndarray[Any, np.dtype[np.float64]],
    np.ndarray[Any, np.dtype[np.int64]],
    np.ndarray[Any, np.dtype[np.float64]],
    list[str],
]:
    """Construct strictly causal feature matrix X[t] -> label y[t]=(close[t+1] > close[t])."""
    ordered = sorted(bars, key=lambda b: b.timestamp)
    if len(ordered) < 35:
        raise ValueError("Time-aware ML requires at least 35 sequential bars")

    closes = np.array([float(b.close) for b in ordered], dtype=np.float64)
    vols = np.array([max(1.0, float(b.volume)) for b in ordered], dtype=np.float64)
    bids = np.array([float(b.bid) for b in ordered], dtype=np.float64)
    asks = np.array([float(b.ask) for b in ordered], dtype=np.float64)

    rows_x: list[list[float]] = []
    rows_y: list[int] = []
    ts_list: list[str] = []

    start_idx = 20
    # Strictly supervised up to len-2 so y[t] uses close[t+1]; keep last row for live inference
    for t in range(start_idx, len(ordered) - 1):
        ret_1 = math.log(max(1e-9, closes[t]) / max(1e-9, closes[t - 1]))
        ret_5 = math.log(max(1e-9, closes[t]) / max(1e-9, closes[t - 5]))
        log_rets = np.diff(np.log(np.maximum(1e-9, closes[t - 10 : t + 1])))
        vol_10 = float(np.std(log_rets))
        sma_5 = float(np.mean(closes[t - 4 : t + 1]))
        sma_20 = float(np.mean(closes[t - 19 : t + 1]))
        ma_ratio = (sma_5 - sma_20) / max(1e-9, sma_20)

        # Rolling 14-bar RSI normalized [0, 1]
        diffs = np.diff(closes[t - 14 : t + 1])
        gains = float(np.mean(np.maximum(diffs, 0.0)))
        losses = float(np.mean(np.maximum(-diffs, 0.0)))
        rsi_norm = 1.0 if losses == 0.0 else (gains / (gains + losses))

        spread_bps = max(0.0, asks[t] - bids[t]) / max(1e-9, closes[t]) * 10_000.0
        vol_ratio = vols[t] / max(1e-9, float(np.mean(vols[t - 9 : t + 1])))

        rows_x.append([ret_1, ret_5, vol_10, ma_ratio, rsi_norm, spread_bps, vol_ratio])
        rows_y.append(1 if closes[t + 1] > closes[t] else 0)
        ts_list.append(ordered[t].timestamp.isoformat())

    # Latest causal feature vector at final bar t = len(ordered) - 1
    t_last = len(ordered) - 1
    log_rets_last = np.diff(np.log(np.maximum(1e-9, closes[t_last - 10 : t_last + 1])))
    diffs_last = np.diff(closes[t_last - 14 : t_last + 1])
    gains_l = float(np.mean(np.maximum(diffs_last, 0.0)))
    losses_l = float(np.mean(np.maximum(-diffs_last, 0.0)))
    rsi_l = 1.0 if losses_l == 0.0 else (gains_l / (gains_l + losses_l))
    sma_5_l = float(np.mean(closes[t_last - 4 : t_last + 1]))
    sma_20_l = float(np.mean(closes[t_last - 19 : t_last + 1]))
    latest_x = np.array(
        [
            [
                math.log(max(1e-9, closes[t_last]) / max(1e-9, closes[t_last - 1])),
                math.log(max(1e-9, closes[t_last]) / max(1e-9, closes[t_last - 5])),
                float(np.std(log_rets_last)),
                (sma_5_l - sma_20_l) / max(1e-9, sma_20_l),
                rsi_l,
                max(0.0, asks[t_last] - bids[t_last]) / max(1e-9, closes[t_last]) * 10_000.0,
                vols[t_last] / max(1e-9, float(np.mean(vols[t_last - 9 : t_last + 1]))),
            ]
        ],
        dtype=np.float64,
    )

    return (
        np.array(rows_x, dtype=np.float64),
        np.array(rows_y, dtype=np.int64),
        latest_x,
        ts_list,
    )


def _make_estimator(model_name: str, seed: int) -> Any:
    if model_name == "logistic_regression":
        return Pipeline(
            [
                ("scaler", StandardScaler()),
                ("clf", LogisticRegression(max_iter=500, random_state=seed)),
            ]
        )
    if model_name == "random_forest":
        return RandomForestClassifier(
            n_estimators=100, max_depth=4, min_samples_leaf=3, random_state=seed
        )
    if model_name == "gradient_boosting":
        return GradientBoostingClassifier(
            n_estimators=80, max_depth=2, learning_rate=0.05, random_state=seed
        )
    raise ValueError(f"Unsupported model_name={model_name}; expected {sorted(SUPPORTED_MODELS)}")


def _shannon_entropy(prob: float) -> float:
    p = min(1.0 - 1e-9, max(1e-9, prob))
    return -(p * math.log2(p) + (1.0 - p) * math.log2(1.0 - p))


def _extract_feature_importance(estimator: Any, model_name: str) -> dict[str, float]:
    if model_name == "logistic_regression":
        coefs = np.abs(estimator.named_steps["clf"].coef_[0])
        raw = coefs / max(1e-12, float(np.sum(coefs)))
    else:
        imp = np.asarray(estimator.feature_importances_, dtype=np.float64)
        raw = imp / max(1e-12, float(np.sum(imp)))
    pairs = sorted(
        ((name, round(float(val), 4)) for name, val in zip(FEATURE_NAMES, raw, strict=True)),
        key=lambda item: item[1],
        reverse=True,
    )
    return dict(pairs)


def train_and_evaluate_time_aware_model(
    *,
    bars: list[BarData],
    model_name: str = "logistic_regression",
    train_ratio: float = 0.70,
    seed: int = 42,
) -> TimeAwareMLResult:
    """Train & evaluate classifier using strict chronological split + 1-bar purge gap."""
    if model_name not in SUPPORTED_MODELS:
        raise ValueError(f"Unsupported model {model_name}")
    if not (0.5 <= train_ratio <= 0.85):
        raise ValueError("train_ratio must be in [0.5, 0.85]")

    x_all, y_all, latest_x, _ = build_causal_feature_matrix(bars)
    n_total = len(y_all)
    split_idx = int(n_total * train_ratio)
    purge_gap = 1
    test_start = split_idx + purge_gap
    if split_idx < 10 or n_total - test_start < 5:
        raise ValueError("Insufficient samples after chronological purge gap")

    x_train, y_train = x_all[:split_idx], y_all[:split_idx]
    x_test, y_test = x_all[test_start:], y_all[test_start:]

    # TimeSeriesSplit CV inside training block only (no future leakage)
    tscv = TimeSeriesSplit(n_splits=min(3, max(2, len(y_train) // 8)))
    cv_scores: list[float] = []
    for tr_i, va_i in tscv.split(x_train):
        if len(np.unique(y_train[tr_i])) < 2:
            continue
        est_cv = _make_estimator(model_name, seed)
        est_cv.fit(x_train[tr_i], y_train[tr_i])
        cv_scores.append(float(accuracy_score(y_train[va_i], est_cv.predict(x_train[va_i]))))

    # Guard degenerate single-class training windows cleanly
    if len(np.unique(y_train)) < 2:
        raise ValueError("Training split contains only one class; need longer or noisier series")

    est = _make_estimator(model_name, seed)
    est.fit(x_train, y_train)

    y_pred = est.predict(x_test)
    probs = est.predict_proba(x_test)[:, 1]
    latest_prob = float(est.predict_proba(latest_x)[0, 1])
    latest_ent = _shannon_entropy(latest_prob)
    mean_ent = float(np.mean([_shannon_entropy(float(p)) for p in probs]))

    roc_auc: float | None = None
    if len(np.unique(y_test)) == 2:
        roc_auc = round(float(roc_auc_score(y_test, probs)), 4)

    pos_rate = float(np.mean(y_test))
    baseline_maj = max(pos_rate, 1.0 - pos_rate)

    return TimeAwareMLResult(
        symbol=bars[0].symbol,
        model_name=model_name,
        data_source=bars[0].data_source,
        split_method=f"Chronological {int(train_ratio * 100)}/{int((1 - train_ratio) * 100)} "
        "(1-bar purge, zero shuffle)",
        n_train=len(y_train),
        n_test=len(y_test),
        accuracy=round(float(accuracy_score(y_test, y_pred)), 4),
        balanced_accuracy=round(float(balanced_accuracy_score(y_test, y_pred)), 4),
        baseline_majority_accuracy=round(baseline_maj, 4),
        precision=round(float(precision_score(y_test, y_pred, zero_division=0)), 4),
        recall=round(float(recall_score(y_test, y_pred, zero_division=0)), 4),
        f1_score=round(float(f1_score(y_test, y_pred, zero_division=0)), 4),
        roc_auc=roc_auc,
        brier_score=round(float(brier_score_loss(y_test, probs)), 4),
        cv_accuracy_mean=round(float(np.mean(cv_scores)) if cv_scores else 0.0, 4),
        cv_accuracy_std=round(float(np.std(cv_scores)) if cv_scores else 0.0, 4),
        feature_importance=_extract_feature_importance(est, model_name),
        latest_prob_up=round(latest_prob, 4),
        latest_prediction="UP" if latest_prob >= 0.5 else "DOWN",
        latest_entropy_uncertainty=round(latest_ent, 4),
        latest_confidence=round(abs(latest_prob - 0.5) * 2.0, 4),
        mean_test_entropy=round(mean_ent, 4),
    )
